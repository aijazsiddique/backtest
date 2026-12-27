"""Computes operands on the bar table, with caching so a feature used twice is computed once."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from ..spec import Operand, resolve
from . import basic, orderflow, profile, smc

GROUPS = {
    "price": (basic.PRICE_OUTPUTS, basic.PRICE_PARAMS),
    "time": (basic.TIME_OUTPUTS, {}),
    "smc": (smc.OUTPUTS, smc.PARAMS),
    "vp": (profile.VP_OUTPUTS, profile.VP_PARAMS),
    "mp": (profile.MP_OUTPUTS, profile.MP_PARAMS),
    "of": (orderflow.OUTPUTS, orderflow.PARAMS),
}

BOOLEAN_OUTPUTS = set(
    [o for o in smc.OUTPUTS if o not in ("swing_high", "swing_low", "trend")]
    + ["at_lvn", "ib_break_up", "ib_break_down", "open_above_prev_value", "open_below_prev_value",
       "open_inside_prev_value", "open_drive_up", "open_drive_down", "bull_divergence", "bear_divergence",
       "strong_buying", "strong_selling", "buy_streak", "sell_streak", "is_expiry_day"]
)


def catalog() -> dict:
    return {
        "groups": {k: {"outputs": v[0], "params": v[1]} for k, v in GROUPS.items()},
        "boolean_outputs": sorted(BOOLEAN_OUTPUTS),
        "talib": basic.talib_catalog(),
    }


class FeatureContext:
    def __init__(self, m1: pd.DataFrame, bars: pd.DataFrame, expiries: list, params: dict, strike_step: int,
                 cache: dict | None = None):
        self.m1 = m1
        self.bars = bars
        self.expiries = expiries
        self.params = params
        self.strike_step = strike_step
        # shared across optimizer trials: a feature with the same resolved params is computed once
        self._cache: dict[str, dict[str, pd.Series]] = cache if cache is not None else {}

    def _group(self, kind: str, name: str | None, raw_params: dict) -> dict[str, pd.Series]:
        p = {k: resolve(v, self.params) for k, v in (raw_params or {}).items()}
        if kind in ("vp", "mp") and "bin_size" not in p:
            p["bin_size"] = max(1.0, self.strike_step / 10.0)
        key = json.dumps([kind, name if kind == "talib" else None, sorted(p.items())])
        if key in self._cache:
            return self._cache[key]
        defaults = GROUPS.get(kind, ([], {}))[1]
        kw = {k: p.get(k, v) for k, v in defaults.items()}
        if kind == "talib":
            res = basic.talib_feature(self.bars, name or "", p)
        elif kind == "price":
            res = basic.price(self.m1, self.bars, **kw)
        elif kind == "time":
            res = basic.time_features(self.bars, self.expiries)
        elif kind == "smc":
            res = smc.compute(self.bars, **kw)
        elif kind == "vp":
            res = profile.compute_volume_profile(self.m1, self.bars, **kw)
        elif kind == "mp":
            res = profile.compute_market_profile(self.m1, self.bars, **kw)
        elif kind == "of":
            res = orderflow.compute(self.m1, self.bars, **kw)
        else:
            raise ValueError(f"unknown feature kind {kind}")
        self._cache[key] = res
        return res

    def series(self, op: Operand) -> pd.Series:
        idx = self.bars.index
        if op.kind == "value":
            return pd.Series(resolve(op.value if op.value is not None else 0, self.params), index=idx, dtype=float)
        grp = self._group(op.kind, op.name, op.params)
        if op.kind == "talib":
            out = op.output or next(iter(grp))
        else:
            out = op.name
        if out not in grp:
            raise ValueError(f"{op.kind} has no output {out!r}; available: {', '.join(grp)}")
        s = grp[out]
        if s.dtype == bool:
            s = s.astype(float)
        if op.shift:
            s = s.shift(int(op.shift))
        return s


def evaluate(node, ctx: FeatureContext) -> np.ndarray:
    """Return a boolean array (True where the rule holds at that bar's close)."""
    n = len(ctx.bars)
    if node is None:
        return np.zeros(n, bool)
    if getattr(node, "type", None) == "group":
        if not node.items:
            return np.zeros(n, bool)
        parts = [evaluate(it, ctx) for it in node.items]
        return np.logical_and.reduce(parts) if node.logic == "all" else np.logical_or.reduce(parts)
    left = ctx.series(node.left)
    right = ctx.series(node.right) if node.right is not None else pd.Series(0.0, index=left.index)
    op = node.op
    with np.errstate(invalid="ignore"):
        if op == ">":
            r = left > right
        elif op == "<":
            r = left < right
        elif op == ">=":
            r = left >= right
        elif op == "<=":
            r = left <= right
        elif op == "==":
            r = left == right
        elif op == "!=":
            r = left != right
        elif op == "crosses_above":
            r = (left > right) & (left.shift(1) <= right.shift(1))
        elif op == "crosses_below":
            r = (left < right) & (left.shift(1) >= right.shift(1))
        elif op == "is_true":
            r = left > 0.5
        elif op == "is_false":
            r = left <= 0.5
        else:
            raise ValueError(op)
    r = r.fillna(False).to_numpy(bool) if hasattr(r, "fillna") else np.asarray(r, bool)
    w = max(1, int(node.within))
    if w > 1:
        r = pd.Series(r).rolling(w, min_periods=1).max().to_numpy().astype(bool)
    return r
