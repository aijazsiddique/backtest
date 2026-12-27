"""Indian index option charges. Rates change, so they are dated and editable in Settings.

Sources (checked Dec 2026): STT on options premium (sell side) 0.0625% until 30 Sep 2024, 0.1% from
1 Oct 2024, 0.15% from 1 Apr 2026 (Budget 2026). NSE option transaction charge 0.03503% of premium
from 1 Oct 2024 (0.0495% before). BSE Sensex options 0.0325%. SEBI fee Rs 10 per crore. Stamp duty
0.003% on the buy side. GST 18% on brokerage, exchange and SEBI charges.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date

import pandas as pd


@dataclass
class CostModel:
    brokerage_per_order: float = 20.0
    stt_schedule: list = field(default_factory=lambda: [
        ["2000-01-01", 0.000625], ["2024-10-01", 0.001], ["2026-04-01", 0.0015]])
    nse_txn_schedule: list = field(default_factory=lambda: [["2000-01-01", 0.000495], ["2024-10-01", 0.0003503]])
    bse_txn_schedule: list = field(default_factory=lambda: [["2000-01-01", 0.0005], ["2024-10-01", 0.000325]])
    sebi_rate: float = 0.000001
    stamp_rate: float = 0.00003
    gst_rate: float = 0.18

    @staticmethod
    def _rate(schedule: list, d) -> float:
        d = pd.Timestamp(d).date()
        r = schedule[0][1]
        for start, rate in schedule:
            if d >= pd.Timestamp(start).date():
                r = rate
        return float(r)

    def order_cost(self, d, exchange: str, side: str, price: float, qty: int) -> float:
        turnover = price * qty
        brokerage = self.brokerage_per_order if qty > 0 else 0.0
        txn_rate = self._rate(self.nse_txn_schedule if exchange == "NSE" else self.bse_txn_schedule, d)
        txn = turnover * txn_rate
        sebi = turnover * self.sebi_rate
        stt = turnover * self._rate(self.stt_schedule, d) if side == "sell" else 0.0
        stamp = turnover * self.stamp_rate if side == "buy" else 0.0
        gst = (brokerage + txn + sebi) * self.gst_rate
        return brokerage + txn + sebi + stt + stamp + gst

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "CostModel":
        if not d:
            return cls()
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)
