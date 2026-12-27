"""Angel One SmartAPI client (REST). Docs: https://smartapi.angelone.in/docs

Credentials (entered by the user in Settings, stored encrypted): api_key, client_code, mpin, totp_secret.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Optional

import httpx
import pandas as pd
import pyotp

from ..config import _env
from .base import Broker, BrokerError, NotLoggedIn, OrderRequest, OrderResult, OrderStatus, candles_frame

ROOT = "https://apiconnect.angelone.in"
SCRIP_MASTER = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"


class Angel(Broker):
    name = "angel"

    def __init__(self, creds: dict, token: Optional[dict] = None, client: Optional[httpx.Client] = None):
        self.creds = creds or {}
        self.session = token or {}
        self.http = client or httpx.Client(timeout=20.0)
        self._last_call = 0.0

    def _headers(self, auth: bool = True) -> dict:
        h = {"Content-Type": "application/json", "Accept": "application/json", "X-UserType": "USER",
             "X-SourceID": "WEB", "X-ClientLocalIP": "127.0.0.1",
             "X-ClientPublicIP": _env("BT_PUBLIC_IP", "31.97.188.108"), "X-MACAddress": "02:00:00:00:00:01",
             "X-PrivateKey": self.creds.get("api_key", "")}
        if auth:
            jwt = self.session.get("jwt")
            if not jwt:
                raise NotLoggedIn("Angel One is not logged in today")
            h["Authorization"] = f"Bearer {jwt}"
        return h

    def _post(self, path: str, body: dict, auth: bool = True) -> dict:
        wait = 0.35 - (time.time() - self._last_call)  # historical API allows ~3 requests/second
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.time()
        for attempt in range(4):
            r = self.http.post(f"{ROOT}{path}", json=body, headers=self._headers(auth))
            try:
                data = r.json()
            except Exception:
                raise BrokerError(f"Angel One HTTP {r.status_code}: {r.text[:300]}")
            code = str(data.get("errorcode") or data.get("errorCode") or "")
            if code in ("AB1004", "AB1021") or r.status_code == 429:  # rate limited
                time.sleep(1.5 + attempt * 2)
                continue
            if code in ("AG8001", "AG8002", "AB8050", "AB8051"):
                raise NotLoggedIn(f"Angel One session expired ({code})")
            if not data.get("status", False):
                raise BrokerError(f"Angel One: {data.get('message')} {code}".strip())
            return data.get("data")
        raise BrokerError("Angel One rate limit: too many requests")

    def login(self) -> dict:
        c = self.creds
        if not all(c.get(k) for k in ("api_key", "client_code", "mpin", "totp_secret")):
            raise NotLoggedIn("Angel One needs API key, client code, MPIN and TOTP secret in Settings")
        totp = pyotp.TOTP(c["totp_secret"].replace(" ", "")).now()
        data = self._post("/rest/auth/angelbroking/user/v1/loginByPassword",
                          {"clientcode": c["client_code"], "password": c["mpin"], "totp": totp}, auth=False)
        jwt = (data or {}).get("jwtToken", "")
        if jwt.startswith("Bearer "):
            jwt = jwt[7:]
        self.session = {"jwt": jwt, "refresh": data.get("refreshToken"), "feed": data.get("feedToken")}
        # Angel sessions last until midnight IST
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        return {**self.session, "expires": time.time() + max(3600, (24 * 3600 - ((now.hour * 3600 + now.minute * 60 + 19800) % 86400)))}

    def is_logged_in(self) -> bool:
        return bool(self.session.get("jwt"))

    # ---- data ------------------------------------------------------------------------------------
    @staticmethod
    def split_key(key: str) -> tuple[str, str]:
        """Our Angel instrument key is '<EXCHANGE>|<token>'."""
        ex, tok = key.split("|", 1)
        return ex, tok

    def candles(self, key: str, start, end, interval_min: int = 1) -> pd.DataFrame:
        interval = {1: "ONE_MINUTE", 3: "THREE_MINUTE", 5: "FIVE_MINUTE", 10: "TEN_MINUTE", 15: "FIFTEEN_MINUTE",
                    30: "THIRTY_MINUTE", 60: "ONE_HOUR"}.get(interval_min, "ONE_MINUTE")
        ex, tok = self.split_key(key)
        start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
        frames, cur = [], start
        while cur <= end:  # about 500 candles per call: one trading day of 1-minute bars is 375
            to = cur
            data = self._post("/rest/secure/angelbroking/historical/v1/getCandleData",
                              {"exchange": ex, "symboltoken": tok, "interval": interval,
                               "fromdate": f"{cur:%Y-%m-%d} 09:15", "todate": f"{to:%Y-%m-%d} 15:30"})
            frames.append(candles_frame(data or []))
            cur = to + pd.Timedelta(days=1)
        return pd.concat(frames, ignore_index=True) if frames else candles_frame([])

    def scrip_master(self) -> list[dict]:
        r = self.http.get(SCRIP_MASTER, timeout=60)
        r.raise_for_status()
        return r.json()

    def ltp(self, keys: list[str]) -> dict[str, float]:
        by_ex: dict[str, list[str]] = {}
        for k in keys:
            ex, tok = self.split_key(k)
            by_ex.setdefault(ex, []).append(tok)
        data = self._post("/rest/secure/angelbroking/market/v1/quote", {"mode": "LTP", "exchangeTokens": by_ex})
        out = {}
        for row in (data or {}).get("fetched", []):
            out[f"{row['exchange']}|{row['symbolToken']}"] = float(row.get("ltp") or 0)
        return out

    # ---- orders ----------------------------------------------------------------------------------
    def place_order(self, req: OrderRequest) -> OrderResult:
        ex, tok = self.split_key(req.instrument_key)
        body = {"variety": "NORMAL", "tradingsymbol": req.symbol, "symboltoken": tok, "transactiontype": req.side,
                "exchange": ex, "ordertype": req.order_type, "producttype": "INTRADAY" if req.product == "intraday"
                else "CARRYFORWARD", "duration": "DAY", "price": f"{float(req.price):.2f}", "quantity": str(int(req.qty)),
                "ordertag": req.tag[:20]}
        try:
            data = self._post("/rest/secure/angelbroking/order/v1/placeOrder", body)
        except BrokerError as e:
            return OrderResult(ok=False, error=str(e), raw={"request": body})
        oid = (data or {}).get("orderid")
        return OrderResult(ok=bool(oid), order_ids=[oid] if oid else [], raw={"request": body, "response": data},
                           error=None if oid else "no order id returned")

    def cancel_order(self, order_id: str) -> OrderResult:
        try:
            data = self._post("/rest/secure/angelbroking/order/v1/cancelOrder", {"variety": "NORMAL", "orderid": order_id})
        except BrokerError as e:
            return OrderResult(ok=False, error=str(e))
        return OrderResult(ok=True, order_ids=[order_id], raw=data)

    def order_status(self, order_id: str) -> OrderStatus:
        r = self.http.get(f"{ROOT}/rest/secure/angelbroking/order/v1/details/{order_id}", headers=self._headers())
        d = (r.json() or {}).get("data") or {}
        st = (d.get("status") or d.get("orderstatus") or "").lower()
        status = "complete" if st == "complete" else "rejected" if st == "rejected" else \
            "cancelled" if st == "cancelled" else "open"
        return OrderStatus(order_id=order_id, status=status, filled_qty=int(float(d.get("filledshares") or 0)),
                           avg_price=float(d.get("averageprice") or 0), message=d.get("text") or "", raw=d)

    def positions(self) -> list[dict]:
        r = self.http.get(f"{ROOT}/rest/secure/angelbroking/order/v1/getPosition", headers=self._headers())
        rows = (r.json() or {}).get("data") or []
        return [{"instrument_key": f"{p.get('exchange')}|{p.get('symboltoken')}", "symbol": p.get("tradingsymbol"),
                 "qty": int(float(p.get("netqty") or 0)), "pnl": float(p.get("pnl") or 0)} for p in rows]

    def funds(self) -> dict:
        r = self.http.get(f"{ROOT}/rest/secure/angelbroking/user/v1/getRMS", headers=self._headers())
        return (r.json() or {}).get("data") or {}
