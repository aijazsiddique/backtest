"""Upstox API v2/v3 client (REST). Docs: https://upstox.com/developer/api-documentation

Credentials (entered by the user in Settings, stored encrypted):
  api_key, api_secret, redirect_uri          - for the daily OAuth login on Upstox's own page
  pin, totp_secret (optional)                - for the TOTP + PIN login without a browser
  sandbox_token (optional)                   - 30-day token for Upstox's order sandbox
"""
from __future__ import annotations

import gzip
import io
import json
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
import pandas as pd
import pyotp

from .base import (Broker, BrokerError, NotLoggedIn, OrderRequest, OrderResult, OrderStatus, candles_frame)

API = "https://api.upstox.com"
HFT = "https://api-hft.upstox.com"
SANDBOX = "https://api-sandbox.upstox.com"
INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/{exch}.json.gz"


def token_expiry(now: Optional[datetime] = None) -> float:
    """Upstox tokens expire at 03:30 IST the next day."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=5, minutes=30)  # IST wall clock
    exp = (now + timedelta(days=1)).replace(hour=3, minute=30, second=0, microsecond=0)
    if now.hour < 3 or (now.hour == 3 and now.minute < 30):
        exp = now.replace(hour=3, minute=30, second=0, microsecond=0)
    return (exp - timedelta(hours=5, minutes=30) - datetime(1970, 1, 1)).total_seconds()


class Upstox(Broker):
    name = "upstox"

    def __init__(self, creds: dict, token: Optional[str] = None, sandbox: bool = False,
                 client: Optional[httpx.Client] = None):
        self.creds = creds or {}
        self.token = token
        self.sandbox = sandbox
        self.http = client or httpx.Client(timeout=20.0)
        self._last_call = 0.0

    # ---- auth ------------------------------------------------------------------------------------
    def authorize_url(self, state: str) -> str:
        q = urllib.parse.urlencode({"client_id": self.creds.get("api_key", ""), "redirect_uri": self.creds.get("redirect_uri", ""),
                                    "response_type": "code", "state": state})
        return f"{API}/v2/login/authorization/dialog?{q}"

    def exchange_code(self, code: str) -> dict:
        r = self.http.post(f"{API}/v2/login/authorization/token", data={
            "code": code, "client_id": self.creds.get("api_key", ""), "client_secret": self.creds.get("api_secret", ""),
            "redirect_uri": self.creds.get("redirect_uri", ""), "grant_type": "authorization_code"},
            headers={"Accept": "application/json"})
        data = self._json(r)
        self.token = data.get("access_token")
        if not self.token:
            raise BrokerError("Upstox did not return an access token")
        return {"access_token": self.token, "expires": token_expiry(), "user_id": data.get("user_id"),
                "user_name": data.get("user_name")}

    def login(self) -> dict:
        """TOTP + PIN login (no browser), when the user saved a PIN and TOTP secret."""
        pin, secret = self.creds.get("pin"), self.creds.get("totp_secret")
        if not (pin and secret):
            raise NotLoggedIn("Upstox needs the daily login on Upstox's page (or a PIN and TOTP secret in Settings)")
        r = self.http.post(f"{API}/v2/totp-login/authorization/token",
                           headers={"x-api-key": self.creds.get("api_key", ""), "Accept": "application/json",
                                    "Content-Type": "application/json"},
                           json={"totp": pyotp.TOTP(secret.replace(" ", "")).now(), "pin": str(pin)})
        data = self._json(r)
        self.token = data.get("access_token")
        if not self.token:
            raise BrokerError("Upstox TOTP login did not return a token")
        return {"access_token": self.token, "expires": token_expiry(), "user_id": data.get("user_id")}

    def is_logged_in(self) -> bool:
        return bool(self.token)

    # ---- plumbing --------------------------------------------------------------------------------
    def _headers(self, sandbox: bool = False) -> dict:
        tok = self.creds.get("sandbox_token") if sandbox else self.token
        if not tok:
            raise NotLoggedIn("Upstox is not logged in today")
        return {"Authorization": f"Bearer {tok}", "Accept": "application/json", "Content-Type": "application/json"}

    def _json(self, r: httpx.Response) -> dict:
        try:
            body = r.json()
        except Exception:
            raise BrokerError(f"Upstox HTTP {r.status_code}: {r.text[:300]}")
        if r.status_code == 401:
            raise NotLoggedIn("Upstox token expired or invalid")
        if r.status_code >= 400 or body.get("status") == "error":
            errs = body.get("errors") or [{}]
            msg = "; ".join(f"{e.get('errorCode', '')} {e.get('message', '')}".strip() for e in errs) or r.text[:300]
            raise BrokerError(f"Upstox: {msg}")
        return body.get("data", body)

    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        # stay well under Upstox's 50 requests/second and 500/minute limits
        wait = 0.13 - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.time()
        for attempt in range(4):
            r = self.http.get(f"{API}{path}", params=params, headers=self._headers())
            if r.status_code == 429:
                time.sleep(2 + attempt * 3)
                continue
            return self._json(r)
        raise BrokerError("Upstox rate limit: too many requests")

    @staticmethod
    def _q(key: str) -> str:
        return urllib.parse.quote(key, safe="")

    # ---- data ------------------------------------------------------------------------------------
    def candles(self, key: str, start, end, interval_min: int = 1) -> pd.DataFrame:
        """Live or recent instruments. Splits the range into ~25-day chunks (1-15 min limit is one month)."""
        start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
        frames = []
        cur = start
        while cur <= end:
            to = min(end, cur + pd.Timedelta(days=25))
            path = f"/v3/historical-candle/{self._q(key)}/minutes/{interval_min}/{to:%Y-%m-%d}/{cur:%Y-%m-%d}"
            data = self._get(path)
            frames.append(candles_frame(data.get("candles", [])))
            cur = to + pd.Timedelta(days=1)
        return pd.concat(frames, ignore_index=True) if frames else candles_frame([])

    def intraday(self, key: str, interval_min: int = 1) -> pd.DataFrame:
        data = self._get(f"/v3/historical-candle/intraday/{self._q(key)}/minutes/{interval_min}")
        return candles_frame(data.get("candles", []))

    def expired_expiries(self, underlying_key: str) -> list[str]:
        data = self._get("/v2/expired-instruments/expiries", {"instrument_key": underlying_key})
        return list(data) if isinstance(data, list) else []

    def expired_option_contracts(self, underlying_key: str, expiry: str) -> list[dict]:
        data = self._get("/v2/expired-instruments/option/contract",
                         {"instrument_key": underlying_key, "expiry_date": expiry})
        return list(data) if isinstance(data, list) else []

    def expired_future_contracts(self, underlying_key: str, expiry: str) -> list[dict]:
        data = self._get("/v2/expired-instruments/future/contract",
                         {"instrument_key": underlying_key, "expiry_date": expiry})
        return list(data) if isinstance(data, list) else []

    def expired_candles(self, expired_key: str, start, end, interval: str = "1minute") -> pd.DataFrame:
        start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
        data = self._get(f"/v2/expired-instruments/historical-candle/{self._q(expired_key)}/{interval}/"
                         f"{end:%Y-%m-%d}/{start:%Y-%m-%d}")
        return candles_frame(data.get("candles", []))

    def option_contracts(self, underlying_key: str, expiry: Optional[str] = None) -> list[dict]:
        params = {"instrument_key": underlying_key}
        if expiry:
            params["expiry_date"] = expiry
        data = self._get("/v2/option/contract", params)
        return list(data) if isinstance(data, list) else []

    def futures(self, exchange: str, underlying_symbol: str) -> list[dict]:
        """Current futures contracts from the public instruments file."""
        r = self.http.get(INSTRUMENTS_URL.format(exch=exchange))
        r.raise_for_status()
        rows = json.load(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(r.content)), "utf-8"))
        return [x for x in rows if x.get("instrument_type") == "FUT"
                and (x.get("underlying_symbol") or "").upper() == underlying_symbol.upper()]

    def ltp(self, keys: list[str]) -> dict[str, float]:
        if not keys:
            return {}
        data = self._get("/v3/market-quote/ltp", {"instrument_key": ",".join(keys)})
        out = {}
        for v in (data or {}).values():
            k = v.get("instrument_token") or v.get("instrument_key")
            if k:
                out[k] = float(v.get("last_price", 0) or 0)
        return out

    # ---- orders ----------------------------------------------------------------------------------
    def place_order(self, req: OrderRequest) -> OrderResult:
        body = {"quantity": int(req.qty), "product": "I" if req.product == "intraday" else "D", "validity": "DAY",
                "price": round(float(req.price), 2), "tag": req.tag[:20], "instrument_token": req.instrument_key,
                "order_type": req.order_type, "transaction_type": req.side, "disclosed_quantity": 0,
                "trigger_price": 0, "is_amo": False, "slice": True}
        host = SANDBOX if self.sandbox else HFT
        r = self.http.post(f"{host}/v3/order/place", json=body, headers=self._headers(self.sandbox))
        try:
            data = self._json(r)
        except BrokerError as e:
            return OrderResult(ok=False, error=str(e), raw={"request": body})
        return OrderResult(ok=True, order_ids=list(data.get("order_ids", [])), raw={"request": body, "response": data})

    def cancel_order(self, order_id: str) -> OrderResult:
        host = SANDBOX if self.sandbox else HFT
        r = self.http.delete(f"{host}/v3/order/cancel", params={"order_id": order_id},
                             headers=self._headers(self.sandbox))
        try:
            data = self._json(r)
        except BrokerError as e:
            return OrderResult(ok=False, error=str(e))
        return OrderResult(ok=True, order_ids=[order_id], raw=data)

    def order_status(self, order_id: str) -> OrderStatus:
        if self.sandbox:
            return OrderStatus(order_id=order_id, status="unknown", message="sandbox has no order book")
        d = self._get("/v2/order/details", {"order_id": order_id})
        st = (d.get("status") or "").lower()
        status = {"complete": "complete", "rejected": "rejected", "cancelled": "cancelled"}.get(st, "open")
        return OrderStatus(order_id=order_id, status=status, filled_qty=int(d.get("filled_quantity") or 0),
                           avg_price=float(d.get("average_price") or 0), message=d.get("status_message") or "", raw=d)

    def positions(self) -> list[dict]:
        data = self._get("/v2/portfolio/short-term-positions")
        return [{"instrument_key": p.get("instrument_token"), "symbol": p.get("trading_symbol"),
                 "qty": int(p.get("quantity") or 0), "pnl": float(p.get("pnl") or 0)} for p in (data or [])]

    def funds(self) -> dict:
        return self._get("/v2/user/get-funds-and-margin")
