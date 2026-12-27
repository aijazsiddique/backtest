"""Common broker interface. Each broker turns its own formats into these plain shapes."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import pandas as pd


class BrokerError(Exception):
    pass


class NotLoggedIn(BrokerError):
    pass


@dataclass
class OrderRequest:
    instrument_key: str  # broker's id for the contract (Upstox key or Angel token)
    symbol: str
    side: str  # BUY / SELL
    qty: int
    price: float  # limit price
    order_type: str = "LIMIT"
    product: str = "intraday"  # intraday | carry
    tag: str = "bt"
    exchange: str = "NFO"


@dataclass
class OrderResult:
    ok: bool
    order_ids: list = field(default_factory=list)
    raw: Optional[dict] = None
    error: Optional[str] = None


@dataclass
class OrderStatus:
    order_id: str
    status: str  # open | complete | rejected | cancelled | unknown
    filled_qty: int = 0
    avg_price: float = 0.0
    message: str = ""
    raw: Optional[dict] = None


class Broker:
    name = "base"

    def login(self) -> dict:
        raise NotImplementedError

    def is_logged_in(self) -> bool:
        raise NotImplementedError

    # data
    def candles(self, key: str, start, end, interval_min: int = 1) -> pd.DataFrame:
        raise NotImplementedError

    def ltp(self, keys: list[str]) -> dict[str, float]:
        raise NotImplementedError

    # orders
    def place_order(self, req: OrderRequest) -> OrderResult:
        raise NotImplementedError

    def cancel_order(self, order_id: str) -> OrderResult:
        raise NotImplementedError

    def order_status(self, order_id: str) -> OrderStatus:
        raise NotImplementedError

    def positions(self) -> list[dict]:
        raise NotImplementedError

    def funds(self) -> dict:
        raise NotImplementedError


def candles_frame(rows: list, with_oi: bool = True) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume", "oi"])
    width = len(rows[0])
    cols = ["ts", "open", "high", "low", "close", "volume", "oi"][:width]
    df = pd.DataFrame(rows, columns=cols)
    if "oi" not in df.columns:
        df["oi"] = 0.0
    df["ts"] = pd.to_datetime(df["ts"])
    if getattr(df["ts"].dt, "tz", None) is not None:
        df["ts"] = df["ts"].dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    return df.sort_values("ts").reset_index(drop=True)
