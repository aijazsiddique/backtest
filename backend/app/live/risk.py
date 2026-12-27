"""Risk limits and the kill switch. Every live order passes through check_order() first."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from .. import db
from ..config import settings

IST = timedelta(hours=5, minutes=30)


def ist_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None) + IST


def today_str() -> str:
    return ist_now().strftime("%Y-%m-%d")


@dataclass
class RiskLimits:
    max_lots_per_order: int = 1
    max_open_positions: int = 1
    max_orders_per_day: int = 10
    daily_loss_limit: float = 3000.0  # rupees; 0 = none (not allowed for live)
    trade_start: str = "09:20"
    trade_end: str = "15:15"
    product: str = "intraday"
    limit_buffer_pct: float = 1.0  # limit price = LTP +/- this %
    max_price_age_sec: int = 15
    broker_stop_order: bool = False

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "RiskLimits":
        d = d or {}
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def to_dict(self) -> dict:
        return asdict(self)


def kill_switch_on() -> bool:
    return bool(db.kv_get("kill_switch", False))


def set_kill_switch(on: bool, reason: str = "") -> None:
    db.kv_set("kill_switch", bool(on))
    db.log(f"Kill switch {'ON' if on else 'off'}{': ' + reason if reason else ''}", "warning" if on else "info", "risk")


def day_pnl(deployment_id: int, day: Optional[str] = None) -> float:
    day = day or today_str()
    r = db.q1("SELECT COALESCE(SUM(net_pnl),0) AS p FROM positions WHERE deployment_id=? AND status='closed' "
              "AND substr(exit_time,1,10)=?", (deployment_id, day))
    return float(r["p"] if r else 0.0)


def orders_today(deployment_id: int) -> int:
    now = time.time()
    start = now - ((now + 19800) % 86400)  # IST midnight as a Unix time
    r = db.q1("SELECT COUNT(*) AS n FROM orders WHERE deployment_id=? AND ts>=? AND mode IN ('live','sandbox')",
              (deployment_id, start))
    return int(r["n"])


class RiskBlocked(Exception):
    pass


def check_live_allowed(dep: dict, limits: RiskLimits) -> None:
    if not settings.live_trading_enabled:
        raise RiskBlocked("Live trading is switched off on the server (BT_LIVE_TRADING_ENABLED=false)")
    if kill_switch_on():
        raise RiskBlocked("Kill switch is on")
    if not dep.get("armed") or dep.get("armed_day") != today_str():
        raise RiskBlocked("Strategy is not armed for today")
    if limits.daily_loss_limit <= 0:
        raise RiskBlocked("A daily loss limit is required for live trading")


def check_order(dep: dict, limits: RiskLimits, lots: int, is_exit: bool, open_positions: int,
                unrealized: float = 0.0) -> None:
    """Raise RiskBlocked when an order must not go out. Exits are allowed even after limits are hit,
    so a position can always be closed; the kill switch never blocks an exit."""
    if dep["mode"] in ("live", "sandbox"):
        if not is_exit:
            check_live_allowed(dep, limits) if dep["mode"] == "live" else None
    if is_exit:
        return
    if kill_switch_on():
        raise RiskBlocked("Kill switch is on")
    if lots > limits.max_lots_per_order:
        raise RiskBlocked(f"{lots} lots is above the limit of {limits.max_lots_per_order}")
    if open_positions >= limits.max_open_positions:
        raise RiskBlocked("Maximum open positions reached")
    if dep["mode"] in ("live", "sandbox") and orders_today(dep["id"]) >= limits.max_orders_per_day:
        raise RiskBlocked("Maximum orders for today reached")
    loss = day_pnl(dep["id"]) + unrealized
    if limits.daily_loss_limit > 0 and loss <= -abs(limits.daily_loss_limit):
        raise RiskBlocked(f"Daily loss limit reached ({loss:.0f})")
    now = ist_now().strftime("%H:%M")
    if not (limits.trade_start <= now <= limits.trade_end):
        raise RiskBlocked(f"Outside trading hours {limits.trade_start}-{limits.trade_end}")
