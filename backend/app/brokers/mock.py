"""A fake broker for tests: answers like a real one, never touches a real account."""
from __future__ import annotations

import itertools

import pandas as pd

from .base import Broker, OrderRequest, OrderResult, OrderStatus


class MockBroker(Broker):
    name = "mock"

    def __init__(self, prices: dict[str, float] | None = None, reject: bool = False, fill: bool = True):
        self.prices = dict(prices or {})
        self.reject = reject
        self.fill = fill
        self.orders: dict[str, dict] = {}
        self._ids = itertools.count(1000)

    def login(self) -> dict:
        return {"access_token": "mock", "expires": 9e9}

    def is_logged_in(self) -> bool:
        return True

    def candles(self, key, start, end, interval_min=1):
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume", "oi"])

    def ltp(self, keys):
        return {k: self.prices.get(k, 100.0) for k in keys}

    def place_order(self, req: OrderRequest) -> OrderResult:
        if self.reject:
            return OrderResult(ok=False, error="RMS: rejected by mock")
        oid = str(next(self._ids))
        self.orders[oid] = {"req": req, "status": "complete" if self.fill else "open"}
        return OrderResult(ok=True, order_ids=[oid], raw={"mock": True})

    def cancel_order(self, order_id):
        if order_id in self.orders:
            self.orders[order_id]["status"] = "cancelled"
        return OrderResult(ok=True, order_ids=[order_id])

    def order_status(self, order_id):
        o = self.orders.get(order_id)
        if not o:
            return OrderStatus(order_id=order_id, status="unknown")
        req = o["req"]
        filled = req.qty if o["status"] == "complete" else 0
        return OrderStatus(order_id=order_id, status=o["status"], filled_qty=filled, avg_price=req.price)

    def positions(self):
        net: dict[str, int] = {}
        for o in self.orders.values():
            if o["status"] == "complete":
                r = o["req"]
                net[r.instrument_key] = net.get(r.instrument_key, 0) + (r.qty if r.side == "BUY" else -r.qty)
        return [{"instrument_key": k, "symbol": k, "qty": v, "pnl": 0.0} for k, v in net.items()]

    def funds(self):
        return {"available_margin": 1_000_000}
