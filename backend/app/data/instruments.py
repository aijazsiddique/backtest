"""Static facts about the two underlyings. Lot sizes and expiry days are NOT here on purpose:
they change over time and always come from the broker's contract data."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Underlying:
    name: str  # our id
    label: str
    strike_step: int
    exchange: str  # NSE / BSE
    fo_segment: str  # Upstox segment of options
    upstox_index_key: str
    angel_index_token: str
    angel_index_exchange: str
    angel_fo_exchange: str
    freeze_qty_default: int  # used only when the broker data has no freeze quantity


UNDERLYINGS: dict[str, Underlying] = {
    "NIFTY": Underlying(
        name="NIFTY",
        label="Nifty 50",
        strike_step=50,
        exchange="NSE",
        fo_segment="NSE_FO",
        upstox_index_key="NSE_INDEX|Nifty 50",
        angel_index_token="99926000",
        angel_index_exchange="NSE",
        angel_fo_exchange="NFO",
        freeze_qty_default=1800,
    ),
    "SENSEX": Underlying(
        name="SENSEX",
        label="Sensex",
        strike_step=100,
        exchange="BSE",
        fo_segment="BSE_FO",
        upstox_index_key="BSE_INDEX|SENSEX",
        angel_index_token="99919000",
        angel_index_exchange="BSE",
        angel_fo_exchange="BFO",
        freeze_qty_default=1000,
    ),
}

SESSION_START = (9, 15)
SESSION_END = (15, 30)
IST = "Asia/Kolkata"


def get_underlying(name: str) -> Underlying:
    try:
        return UNDERLYINGS[name.upper()]
    except KeyError as e:
        raise ValueError(f"Unknown underlying {name!r}; use NIFTY or SENSEX") from e
