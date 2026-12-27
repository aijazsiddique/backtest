"""Live market data for runners: recent 1-minute bars (stored history + today's intraday) and prices."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import pandas as pd

from ..brokers.angel import Angel
from ..brokers.base import Broker
from ..brokers.upstox import Upstox
from ..data import store
from ..data.instruments import get_underlying

IST = timedelta(hours=5, minutes=30)


def ist_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None) + IST


class MarketData:
    def now(self) -> datetime:
        return ist_now()

    def history(self, und: str, days: int = 12) -> tuple[pd.DataFrame, pd.DataFrame]:
        raise NotImplementedError

    def ltp(self, keys: list[str]) -> dict[str, float]:
        raise NotImplementedError

    def contracts(self, und: str) -> pd.DataFrame:
        raise NotImplementedError


class BrokerMarketData(MarketData):
    def __init__(self, broker: Broker):
        self.b = broker
        self._contracts: dict[str, tuple[str, pd.DataFrame]] = {}
        self._backfill_day: dict[str, str] = {}
        self._fut_key: dict[str, tuple[str, Optional[str]]] = {}
        self._scrip: Optional[list] = None
        self._scrip_day = ""

    def _angel_scrip(self) -> list:
        day = ist_now().strftime("%Y-%m-%d")
        if self._scrip is None or self._scrip_day != day:
            self._scrip = self.b.scrip_master()  # type: ignore[attr-defined]
            self._scrip_day = day
        return self._scrip

    def index_key(self, und: str) -> str:
        u = get_underlying(und)
        return u.upstox_index_key if isinstance(self.b, Upstox) else f"{u.angel_index_exchange}|{u.angel_index_token}"

    def fut_key(self, und: str) -> Optional[str]:
        day = ist_now().strftime("%Y-%m-%d")
        if und in self._fut_key and self._fut_key[und][0] == day:
            return self._fut_key[und][1]
        u = get_underlying(und)
        key = None
        try:
            if isinstance(self.b, Upstox):
                futs = sorted(self.b.futures(u.exchange, u.name), key=lambda x: x.get("expiry", 0))
                key = futs[0]["instrument_key"] if futs else None
            elif isinstance(self.b, Angel):
                rows = [r for r in self._angel_scrip() if r.get("name") == u.name and r.get("instrumenttype") == "FUTIDX"
                        and r.get("exch_seg") == u.angel_fo_exchange]
                rows.sort(key=lambda r: pd.Timestamp(r["expiry"]))
                key = f"{u.angel_fo_exchange}|{rows[0]['token']}" if rows else None
        except Exception:
            key = None
        self._fut_key[und] = (day, key)
        return key

    def history(self, und: str, days: int = 12):
        u = get_underlying(und)
        now = ist_now()
        today = pd.Timestamp(now.date())
        start = today - pd.Timedelta(days=days * 7 // 5 + 4)
        # fill any gap between stored history and yesterday once a day
        if self._backfill_day.get(und) != str(today.date()):
            have = store.read_series(und, "index", start, today - pd.Timedelta(days=1))
            last = have["ts"].max().normalize() + pd.Timedelta(days=1) if len(have) else start
            if last < today:
                idx = self.b.candles(self.index_key(und), last, today - pd.Timedelta(days=1), 1)
                store.write_series(u.name, "index", idx)
                fk = self.fut_key(und)
                if fk:
                    store.write_series(u.name, "fut", self.b.candles(fk, last, today - pd.Timedelta(days=1), 1))
            self._backfill_day[und] = str(today.date())
        idx = store.read_series(und, "index", start, today - pd.Timedelta(days=1))
        fut = store.read_series(und, "fut", start, today - pd.Timedelta(days=1))
        if isinstance(self.b, Upstox):
            ti = self.b.intraday(self.index_key(und), 1)
            fk = self.fut_key(und)
            tf = self.b.intraday(fk, 1) if fk else ti.iloc[0:0]
        else:
            ti = self.b.candles(self.index_key(und), today, today, 1)
            fk = self.fut_key(und)
            tf = self.b.candles(fk, today, today, 1) if fk else ti.iloc[0:0]
        cutoff = pd.Timestamp(now) - pd.Timedelta(seconds=62)  # only finished minutes
        ti = ti[ti["ts"] <= cutoff]
        tf = tf[tf["ts"] <= cutoff]
        idx = pd.concat([idx, ti], ignore_index=True).drop_duplicates("ts", keep="last").sort_values("ts")
        fut = pd.concat([fut, tf], ignore_index=True).drop_duplicates("ts", keep="last").sort_values("ts")
        return idx.reset_index(drop=True), fut.reset_index(drop=True)

    def ltp(self, keys):
        return self.b.ltp(keys)

    def contracts(self, und: str) -> pd.DataFrame:
        day = ist_now().strftime("%Y-%m-%d")
        if und in self._contracts and self._contracts[und][0] == day:
            return self._contracts[und][1]
        u = get_underlying(und)
        rows = []
        if isinstance(self.b, Upstox):
            for c in self.b.option_contracts(u.upstox_index_key):
                rows.append({"expiry": pd.Timestamp(c["expiry"]).normalize(), "strike": float(c["strike_price"]),
                             "opt_type": c["instrument_type"].upper(), "instrument_key": c["instrument_key"],
                             "lot_size": int(c.get("lot_size") or 0), "trading_symbol": c.get("trading_symbol"),
                             "freeze_qty": int(c.get("freeze_quantity") or 0) or None, "tick_size": float(c.get("tick_size") or 0.05)})
        elif isinstance(self.b, Angel):
            for r in self._angel_scrip():
                if r.get("name") == u.name and r.get("instrumenttype") == "OPTIDX" and r.get("exch_seg") == u.angel_fo_exchange:
                    sym = r.get("symbol", "")
                    rows.append({"expiry": pd.Timestamp(r["expiry"]).normalize(), "strike": float(r["strike"]) / 100.0,
                                 "opt_type": sym[-2:], "instrument_key": f"{u.angel_fo_exchange}|{r['token']}",
                                 "lot_size": int(float(r.get("lotsize") or 0)), "trading_symbol": sym,
                                 "freeze_qty": None, "tick_size": float(r.get("tick_size") or 5) / 100.0})
        df = pd.DataFrame(rows)
        self._contracts[und] = (day, df)
        return df


class ReplayMarketData(MarketData):
    """Replays stored candles as if they were live. Used by tests and the 'replay' check."""

    def __init__(self, und: str, clock: datetime):
        self.und = und
        self.clock = clock
        self._contracts = store.load_contracts(und)

    def now(self):
        return self.clock

    def history(self, und, days=12):
        start = pd.Timestamp(self.clock) - pd.Timedelta(days=days * 7 // 5 + 4)
        cutoff = pd.Timestamp(self.clock) - pd.Timedelta(seconds=62)
        idx = store.read_series(und, "index", start, self.clock)
        fut = store.read_series(und, "fut", start, self.clock)
        return idx[idx["ts"] <= cutoff].reset_index(drop=True), fut[fut["ts"] <= cutoff].reset_index(drop=True)

    def ltp(self, keys):
        out = {}
        c = self._contracts
        for k in keys:
            row = c[c["instrument_key"] == k]
            if row.empty:
                continue
            r = row.iloc[0]
            df = store.read_option(self.und, r["expiry"], r["strike"], r["opt_type"])
            df = df[df["ts"] <= pd.Timestamp(self.clock) - pd.Timedelta(minutes=1)]
            if len(df):
                out[k] = float(df["close"].iloc[-1])
        return out

    def contracts(self, und):
        return self._contracts
