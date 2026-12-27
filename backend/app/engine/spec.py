"""Strategy definition (stored as JSON). Any number may be {"param": "<name>"} so the optimizer can vary it."""
from __future__ import annotations

from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator

Num = Union[float, int, dict]  # a number or {"param": name}

OPS = [">", "<", ">=", "<=", "==", "!=", "crosses_above", "crosses_below", "is_true", "is_false"]


class Operand(BaseModel):
    kind: Literal["value", "price", "time", "talib", "smc", "vp", "mp", "of"] = "value"
    name: Optional[str] = None  # TA-Lib function name, or output name for price/time/smc/vp/mp/of
    output: Optional[str] = None  # TA-Lib output (e.g. "real", "macdsignal"); others use name
    params: dict[str, Num] = Field(default_factory=dict)
    value: Optional[Num] = None
    shift: int = 0  # bars ago


class Condition(BaseModel):
    type: Literal["cond"] = "cond"
    left: Operand
    op: str = ">"
    right: Optional[Operand] = None
    # optional: the condition counts if it was true on any of the last `within` bars (1 = this bar only)
    within: int = 1

    @field_validator("op")
    @classmethod
    def _op_ok(cls, v):
        if v not in OPS:
            raise ValueError(f"unknown operator {v}")
        return v


class Group(BaseModel):
    type: Literal["group"] = "group"
    logic: Literal["all", "any"] = "all"
    items: list[Union["Condition", "Group"]] = Field(default_factory=list)


Group.model_rebuild()


class Leg(BaseModel):
    side: Literal["buy", "sell"] = "buy"
    strike_mode: Literal["atm_offset", "premium"] = "atm_offset"
    strike_offset: Num = 0  # +N = N strikes out of the money, -N = in the money
    target_premium: Num = 100.0
    expiry: Literal["current", "next"] = "current"
    expiry_day: Literal["trade", "skip", "use_next"] = "trade"
    lots: Num = 1


class Exits(BaseModel):
    sl_type: Literal["none", "pct", "points", "underlying_points"] = "pct"
    sl_value: Num = 30.0
    tgt_type: Literal["none", "pct", "points", "underlying_points"] = "pct"
    tgt_value: Num = 60.0
    trail_type: Literal["none", "pct", "points"] = "none"
    trail_value: Num = 20.0
    trail_activate: Num = 0.0  # profit (same unit as trail_type) before trailing starts
    exit_time: str = "15:15"
    exit_on_opposite: bool = True
    max_hold_minutes: Num = 0  # 0 = no limit


class Filters(BaseModel):
    entry_start: str = "09:20"
    entry_end: str = "14:45"
    max_trades_per_day: Num = 3
    cooldown_minutes: Num = 0
    max_losses_per_day: Num = 0  # 0 = no limit
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])


class Param(BaseModel):
    name: str
    default: float
    min: Optional[float] = None
    max: Optional[float] = None
    step: Optional[float] = None
    is_int: bool = True


class Execution(BaseModel):
    slippage_pct: float = 0.5  # of premium, each side
    slippage_points: float = 0.0
    same_bar_rule: Literal["stop_first", "target_first"] = "stop_first"


class Strategy(BaseModel):
    name: str = "Untitled"
    underlying: Literal["NIFTY", "SENSEX"] = "NIFTY"
    timeframe: int = 5
    long: Optional[Group] = None  # bullish: buy CE, or sell PE
    short: Optional[Group] = None  # bearish: buy PE, or sell CE
    leg: Leg = Field(default_factory=Leg)
    exits: Exits = Field(default_factory=Exits)
    filters: Filters = Field(default_factory=Filters)
    execution: Execution = Field(default_factory=Execution)
    params: list[Param] = Field(default_factory=list)

    @field_validator("timeframe")
    @classmethod
    def _tf_ok(cls, v):
        if v not in (1, 2, 3, 5, 10, 15, 30, 60, 75):
            raise ValueError("timeframe must be one of 1, 2, 3, 5, 10, 15, 30, 60, 75 minutes")
        return v

    def param_values(self, overrides: Optional[dict[str, Any]] = None) -> dict[str, float]:
        vals = {p.name: p.default for p in self.params}
        for k, v in (overrides or {}).items():
            if k in vals:
                vals[k] = float(v)
        for p in self.params:
            if p.is_int:
                vals[p.name] = int(round(vals[p.name]))
        return vals


def resolve(v: Num, params: dict[str, float]) -> float:
    if isinstance(v, dict):
        name = v.get("param")
        if name not in params:
            raise ValueError(f"parameter {name!r} is used but not defined")
        return params[name]
    return float(v)


def example_strategy() -> dict:
    """A starter strategy shown in the builder: EMA cross with a VWAP filter."""
    return {
        "name": "EMA cross + VWAP (example)",
        "underlying": "NIFTY",
        "timeframe": 5,
        "long": {"type": "group", "logic": "all", "items": [
            {"type": "cond", "op": "crosses_above",
             "left": {"kind": "talib", "name": "EMA", "output": "real", "params": {"timeperiod": {"param": "fast"}}},
             "right": {"kind": "talib", "name": "EMA", "output": "real", "params": {"timeperiod": {"param": "slow"}}}},
            {"type": "cond", "op": ">", "left": {"kind": "price", "name": "close"},
             "right": {"kind": "price", "name": "vwap"}},
        ]},
        "short": {"type": "group", "logic": "all", "items": [
            {"type": "cond", "op": "crosses_below",
             "left": {"kind": "talib", "name": "EMA", "output": "real", "params": {"timeperiod": {"param": "fast"}}},
             "right": {"kind": "talib", "name": "EMA", "output": "real", "params": {"timeperiod": {"param": "slow"}}}},
            {"type": "cond", "op": "<", "left": {"kind": "price", "name": "close"},
             "right": {"kind": "price", "name": "vwap"}},
        ]},
        "leg": {"side": "buy", "strike_mode": "atm_offset", "strike_offset": 0, "expiry": "current",
                "expiry_day": "trade", "lots": 1},
        "exits": {"sl_type": "pct", "sl_value": {"param": "sl"}, "tgt_type": "pct", "tgt_value": {"param": "tgt"},
                  "trail_type": "none", "exit_time": "15:15", "exit_on_opposite": True},
        "filters": {"entry_start": "09:30", "entry_end": "14:30", "max_trades_per_day": 3},
        "params": [
            {"name": "fast", "default": 9, "min": 5, "max": 20, "step": 1, "is_int": True},
            {"name": "slow", "default": 21, "min": 15, "max": 50, "step": 1, "is_int": True},
            {"name": "sl", "default": 30, "min": 15, "max": 50, "step": 5, "is_int": True},
            {"name": "tgt", "default": 60, "min": 30, "max": 120, "step": 10, "is_int": True},
        ],
    }
