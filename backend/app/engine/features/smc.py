"""Smart Money Concepts on closed bars, with no look-ahead.

A swing high at bar j needs `length` bars on each side, so it only becomes known at bar j+length.
Every output at bar i uses information up to and including bar i's close.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _confirmed_swings(high: np.ndarray, low: np.ndarray, length: int):
    n = len(high)
    sh = np.full(n, np.nan)  # level of the latest confirmed swing high, known at bar i
    sl = np.full(n, np.nan)
    sh_bar = np.full(n, -1)
    sl_bar = np.full(n, -1)
    last_h, last_l, last_hb, last_lb = np.nan, np.nan, -1, -1
    for i in range(n):
        j = i - length
        if j - length >= 0:
            win_h = high[j - length:j + length + 1]
            if high[j] == win_h.max() and np.argmax(win_h) == length:
                last_h, last_hb = high[j], j
            win_l = low[j - length:j + length + 1]
            if low[j] == win_l.min() and np.argmin(win_l) == length:
                last_l, last_lb = low[j], j
        sh[i], sl[i], sh_bar[i], sl_bar[i] = last_h, last_l, last_hb, last_lb
    return sh, sl, sh_bar, sl_bar


def compute(bars: pd.DataFrame, swing_length: int = 5, fvg_lookback: int = 30, ob_lookback: int = 30,
            min_fvg_points: float = 0.0) -> dict[str, pd.Series]:
    o = bars["open"].to_numpy(float)
    h = bars["high"].to_numpy(float)
    l = bars["low"].to_numpy(float)
    c = bars["close"].to_numpy(float)
    n = len(c)
    idx = bars.index
    sh, sl, sh_bar, sl_bar = _confirmed_swings(h, l, max(1, int(swing_length)))

    bos_bull = np.zeros(n, bool)
    bos_bear = np.zeros(n, bool)
    choch_bull = np.zeros(n, bool)
    choch_bear = np.zeros(n, bool)
    trend = np.zeros(n)
    sweep_high = np.zeros(n, bool)
    sweep_low = np.zeros(n, bool)
    t = 0
    broken_h_bar = -2
    broken_l_bar = -2
    for i in range(1, n):
        if not np.isnan(sh[i]) and sh_bar[i] != broken_h_bar and c[i] > sh[i] and c[i - 1] <= sh[i]:
            if t == -1:
                choch_bull[i] = True
            else:
                bos_bull[i] = True
            t = 1
            broken_h_bar = sh_bar[i]
        elif not np.isnan(sl[i]) and sl_bar[i] != broken_l_bar and c[i] < sl[i] and c[i - 1] >= sl[i]:
            if t == 1:
                choch_bear[i] = True
            else:
                bos_bear[i] = True
            t = -1
            broken_l_bar = sl_bar[i]
        trend[i] = t
        # liquidity sweep: wick through the swing level, close back on the other side
        if not np.isnan(sh[i]) and h[i] > sh[i] and c[i] < sh[i]:
            sweep_high[i] = True
        if not np.isnan(sl[i]) and l[i] < sl[i] and c[i] > sl[i]:
            sweep_low[i] = True

    # Fair value gaps: 3-bar pattern finishing at bar i (fully known at i's close)
    fvg_bull_new = np.zeros(n, bool)
    fvg_bear_new = np.zeros(n, bool)
    in_bull_fvg = np.zeros(n, bool)
    in_bear_fvg = np.zeros(n, bool)
    open_bull: list[list[float]] = []  # [top, bottom, born]
    open_bear: list[list[float]] = []
    for i in range(n):
        if i >= 2:
            if l[i] > h[i - 2] and (l[i] - h[i - 2]) > min_fvg_points:
                fvg_bull_new[i] = True
                open_bull.append([l[i], h[i - 2], i])
            if h[i] < l[i - 2] and (l[i - 2] - h[i]) > min_fvg_points:
                fvg_bear_new[i] = True
                open_bear.append([l[i - 2], h[i], i])
        open_bull = [g for g in open_bull if i - g[2] <= fvg_lookback and l[i] >= g[1] or g[2] == i]
        open_bear = [g for g in open_bear if i - g[2] <= fvg_lookback and h[i] <= g[0] or g[2] == i]
        in_bull_fvg[i] = any(g[2] < i and g[1] <= l[i] <= g[0] for g in open_bull)
        in_bear_fvg[i] = any(g[2] < i and g[1] <= h[i] <= g[0] for g in open_bear)

    # Order blocks: the last opposite candle before a BOS/CHoCH; a later touch is the signal
    bull_ob_touch = np.zeros(n, bool)
    bear_ob_touch = np.zeros(n, bool)
    bull_obs: list[list[float]] = []  # [top, bottom, born]
    bear_obs: list[list[float]] = []
    for i in range(n):
        if bos_bull[i] or choch_bull[i]:
            for k in range(i - 1, max(-1, i - ob_lookback), -1):
                if c[k] < o[k]:
                    bull_obs.append([h[k], l[k], i])
                    break
        if bos_bear[i] or choch_bear[i]:
            for k in range(i - 1, max(-1, i - ob_lookback), -1):
                if c[k] > o[k]:
                    bear_obs.append([h[k], l[k], i])
                    break
        bull_obs = [b for b in bull_obs if i - b[2] <= ob_lookback and c[i] >= b[1]]
        bear_obs = [b for b in bear_obs if i - b[2] <= ob_lookback and c[i] <= b[0]]
        bull_ob_touch[i] = any(b[2] < i and l[i] <= b[0] and c[i] >= b[1] for b in bull_obs)
        bear_ob_touch[i] = any(b[2] < i and h[i] >= b[1] and c[i] <= b[0] for b in bear_obs)

    mid = (sh + sl) / 2.0
    premium = c > mid
    discount = c < mid

    S = lambda a: pd.Series(a, index=idx)  # noqa: E731
    return {
        "swing_high": S(sh), "swing_low": S(sl),
        "bos_bull": S(bos_bull), "bos_bear": S(bos_bear),
        "choch_bull": S(choch_bull), "choch_bear": S(choch_bear),
        "trend": S(trend),
        "fvg_bull_new": S(fvg_bull_new), "fvg_bear_new": S(fvg_bear_new),
        "in_bull_fvg": S(in_bull_fvg), "in_bear_fvg": S(in_bear_fvg),
        "bull_ob_touch": S(bull_ob_touch), "bear_ob_touch": S(bear_ob_touch),
        "sweep_high": S(sweep_high), "sweep_low": S(sweep_low),
        "premium": S(premium), "discount": S(discount),
    }


OUTPUTS = ["swing_high", "swing_low", "bos_bull", "bos_bear", "choch_bull", "choch_bear", "trend",
           "fvg_bull_new", "fvg_bear_new", "in_bull_fvg", "in_bear_fvg", "bull_ob_touch", "bear_ob_touch",
           "sweep_high", "sweep_low", "premium", "discount"]
PARAMS = {"swing_length": 5, "fvg_lookback": 30, "ob_lookback": 30, "min_fvg_points": 0.0}
