"""Order flow from 1-minute futures bars (an estimate) or from recorded ticks (real, when available).

Estimate: each 1-minute bar's volume is split into buying and selling by where it closed in its range
(close location value). It shows pressure, not true bid/ask footprint; the UI labels it "estimated".
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def minute_delta(m1: pd.DataFrame) -> np.ndarray:
    h = m1["f_high"].to_numpy(float)
    l = m1["f_low"].to_numpy(float)
    c = m1["f_close"].to_numpy(float)
    o = m1["f_open"].to_numpy(float)
    v = m1["volume"].to_numpy(float)
    rng = h - l
    clv = np.where(rng > 0, ((c - l) - (h - c)) / np.where(rng > 0, rng, 1), np.sign(c - o))
    if "delta" in m1.columns:  # real delta from recorded ticks overrides the estimate where present
        real = m1["delta"].to_numpy(float)
        return np.where(np.isnan(real), clv * v, real)
    return clv * v


def compute(m1: pd.DataFrame, bars: pd.DataFrame, divergence_lookback: int = 10, strong_ratio: float = 0.3,
            streak: int = 3) -> dict[str, pd.Series]:
    d1 = minute_delta(m1)
    v1 = m1["volume"].to_numpy(float)
    starts = bars["i1_start"].to_numpy(int)
    ends = bars["i1_end"].to_numpy(int)
    cs_d = np.r_[0, np.cumsum(d1)]
    cs_v = np.r_[0, np.cumsum(v1)]
    delta = cs_d[ends + 1] - cs_d[starts]
    vol = cs_v[ends + 1] - cs_v[starts]
    ratio = np.where(vol > 0, delta / np.where(vol > 0, vol, 1), 0.0)
    # cumulative delta, reset each session
    dates = bars["date"].to_numpy()
    cum = np.zeros(len(delta))
    run = 0.0
    for i in range(len(delta)):
        if i == 0 or dates[i] != dates[i - 1]:
            run = 0.0
        run += delta[i]
        cum[i] = run
    close = bars["close"].to_numpy(float)
    lb = max(2, int(divergence_lookback))
    s_close = pd.Series(close)
    s_cum = pd.Series(cum)
    hh = s_close >= s_close.rolling(lb, min_periods=lb).max()
    ll = s_close <= s_close.rolling(lb, min_periods=lb).min()
    cum_hh = s_cum >= s_cum.rolling(lb, min_periods=lb).max()
    cum_ll = s_cum <= s_cum.rolling(lb, min_periods=lb).min()
    bear_div = (hh & ~cum_hh).to_numpy()  # price new high, delta not
    bull_div = (ll & ~cum_ll).to_numpy()
    strong_buy = ratio >= strong_ratio
    strong_sell = ratio <= -strong_ratio
    buy_streak = pd.Series(strong_buy).rolling(max(1, streak), min_periods=max(1, streak)).sum().to_numpy() >= streak
    sell_streak = pd.Series(strong_sell).rolling(max(1, streak), min_periods=max(1, streak)).sum().to_numpy() >= streak
    idx = bars.index
    S = lambda a: pd.Series(a, index=idx)  # noqa: E731
    return {
        "delta": S(delta), "delta_ratio": S(ratio), "cum_delta": S(cum),
        "bull_divergence": S(bull_div), "bear_divergence": S(bear_div),
        "strong_buying": S(strong_buy), "strong_selling": S(strong_sell),
        "buy_streak": S(buy_streak), "sell_streak": S(sell_streak),
    }


OUTPUTS = ["delta", "delta_ratio", "cum_delta", "bull_divergence", "bear_divergence", "strong_buying",
           "strong_selling", "buy_streak", "sell_streak"]
PARAMS = {"divergence_lookback": 10, "strong_ratio": 0.3, "streak": 3}
