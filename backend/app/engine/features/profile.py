"""Volume profile (futures volume spread over index price) and market profile (30-minute TPO).

Levels are in index points. Each TF bar only sees 1-minute data up to its own close.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _value_area(hist: np.ndarray, pct: float) -> tuple[int, int, int]:
    """Return (poc_idx, val_idx, vah_idx) on a histogram."""
    total = hist.sum()
    if total <= 0:
        return -1, -1, -1
    poc = int(np.argmax(hist))
    lo = hi = poc
    acc = hist[poc]
    target = total * pct
    n = len(hist)
    while acc < target and (lo > 0 or hi < n - 1):
        up = hist[hi + 1] if hi < n - 1 else -1
        dn = hist[lo - 1] if lo > 0 else -1
        if up >= dn:
            hi += 1
            acc += hist[hi]
        else:
            lo -= 1
            acc += hist[lo]
    return poc, lo, hi


def _day_grid(lows: np.ndarray, highs: np.ndarray, bin_size: float):
    base = np.floor(lows.min() / bin_size) * bin_size
    top = np.ceil(highs.max() / bin_size) * bin_size
    nb = int(round((top - base) / bin_size)) + 1
    return base, nb


def _spread(hist, base, bin_size, lo, hi, w):
    a = int((lo - base) // bin_size)
    b = int((hi - base) // bin_size)
    if b < a:
        a, b = b, a
    hist[a:b + 1] += w / (b - a + 1)


def compute_volume_profile(m1: pd.DataFrame, bars: pd.DataFrame, bin_size: float = 5.0,
                           value_area_pct: float = 0.70, lvn_ratio: float = 0.25) -> dict[str, pd.Series]:
    n = len(bars)
    out = {k: np.full(n, np.nan) for k in ("prev_poc", "prev_vah", "prev_val", "dev_poc", "dev_vah", "dev_val")}
    at_lvn = np.zeros(n, bool)
    use_vol = m1["volume"].to_numpy(float)
    if use_vol.sum() <= 0:
        use_vol = np.ones(len(m1))  # no futures data: fall back to time-at-price
    lows = m1["low"].to_numpy(float)
    highs = m1["high"].to_numpy(float)
    closes = m1["close"].to_numpy(float)
    bar_end = bars["i1_end"].to_numpy(int)
    bar_date = bars["date"].to_numpy()
    dates = m1["date"].to_numpy()
    day_starts = np.flatnonzero(np.r_[True, dates[1:] != dates[:-1]])
    day_ends = np.r_[day_starts[1:], len(m1)]
    prev = (np.nan, np.nan, np.nan)
    bi = 0
    for ds, de in zip(day_starts, day_ends):
        d = dates[ds]
        base, nb = _day_grid(lows[ds:de], highs[ds:de], bin_size)
        hist = np.zeros(nb)
        k = ds
        while bi < n and bar_date[bi] < d:
            bi += 1
        while bi < n and bar_date[bi] == d:
            end = bar_end[bi]
            while k <= end:
                _spread(hist, base, bin_size, lows[k], highs[k], use_vol[k])
                k += 1
            poc, val, vah = _value_area(hist, value_area_pct)
            if poc >= 0:
                out["dev_poc"][bi] = base + (poc + 0.5) * bin_size
                out["dev_val"][bi] = base + val * bin_size
                out["dev_vah"][bi] = base + (vah + 1) * bin_size
                cb = int((closes[end] - base) // bin_size)
                if 0 <= cb < nb and hist[poc] > 0:
                    at_lvn[bi] = hist[cb] < lvn_ratio * hist[poc] and val <= cb <= vah
            out["prev_poc"][bi], out["prev_vah"][bi], out["prev_val"][bi] = prev
            bi += 1
        while k < de:
            _spread(hist, base, bin_size, lows[k], highs[k], use_vol[k])
            k += 1
        poc, val, vah = _value_area(hist, value_area_pct)
        prev = (base + (poc + 0.5) * bin_size, base + (vah + 1) * bin_size, base + val * bin_size) if poc >= 0 \
            else (np.nan, np.nan, np.nan)
    idx = bars.index
    res = {k: pd.Series(v, index=idx) for k, v in out.items()}
    res["at_lvn"] = pd.Series(at_lvn, index=idx)
    return res


def compute_market_profile(m1: pd.DataFrame, bars: pd.DataFrame, bin_size: float = 5.0, ib_minutes: int = 60,
                           value_area_pct: float = 0.70, period_minutes: int = 30) -> dict[str, pd.Series]:
    n = len(bars)
    names = ["ib_high", "ib_low", "prev_tpo_poc", "prev_tpo_vah", "prev_tpo_val", "prev_day_high", "prev_day_low",
             "prev_day_close", "day_open"]
    vals = {k: np.full(n, np.nan) for k in names}
    flags = {k: np.zeros(n, bool) for k in ("ib_break_up", "ib_break_down", "open_above_prev_value",
                                             "open_below_prev_value", "open_inside_prev_value",
                                             "open_drive_up", "open_drive_down")}
    lows = m1["low"].to_numpy(float)
    highs = m1["high"].to_numpy(float)
    opens = m1["open"].to_numpy(float)
    closes = m1["close"].to_numpy(float)
    mod = m1["mod"].to_numpy(int)
    dates = m1["date"].to_numpy()
    bar_end = bars["i1_end"].to_numpy(int)
    bar_date = bars["date"].to_numpy()
    bar_close = bars["close"].to_numpy(float)
    day_starts = np.flatnonzero(np.r_[True, dates[1:] != dates[:-1]])
    day_ends = np.r_[day_starts[1:], len(m1)]
    prev = {"poc": np.nan, "vah": np.nan, "val": np.nan, "high": np.nan, "low": np.nan, "close": np.nan}
    bi = 0
    for ds, de in zip(day_starts, day_ends):
        d = dates[ds]
        open_px = opens[ds]
        ib_end_mod = 555 + ib_minutes
        ib_mask = mod[ds:de] < ib_end_mod
        ib_last = ds + int(np.flatnonzero(ib_mask)[-1]) if ib_mask.any() else -1
        ib_h = highs[ds:de][ib_mask].max() if ib_mask.any() else np.nan
        ib_l = lows[ds:de][ib_mask].min() if ib_mask.any() else np.nan
        # opening type after the first period
        first_mask = mod[ds:de] < 555 + period_minutes
        first_last = ds + int(np.flatnonzero(first_mask)[-1]) if first_mask.any() else -1
        f_h = highs[ds:de][first_mask].max() if first_mask.any() else np.nan
        f_l = lows[ds:de][first_mask].min() if first_mask.any() else np.nan
        f_c = closes[first_last] if first_last >= 0 else np.nan
        rng = f_h - f_l if first_mask.any() else np.nan
        drive_up = bool(rng > 0 and (open_px - f_l) <= 0.15 * rng and (f_c - f_l) >= 0.75 * rng)
        drive_dn = bool(rng > 0 and (f_h - open_px) <= 0.15 * rng and (f_h - f_c) >= 0.75 * rng)
        broke_up = broke_dn = False
        while bi < n and bar_date[bi] < d:
            bi += 1
        while bi < n and bar_date[bi] == d:
            end = bar_end[bi]
            vals["prev_tpo_poc"][bi] = prev["poc"]
            vals["prev_tpo_vah"][bi] = prev["vah"]
            vals["prev_tpo_val"][bi] = prev["val"]
            vals["prev_day_high"][bi] = prev["high"]
            vals["prev_day_low"][bi] = prev["low"]
            vals["prev_day_close"][bi] = prev["close"]
            vals["day_open"][bi] = open_px
            if not np.isnan(prev["vah"]):
                flags["open_above_prev_value"][bi] = open_px > prev["vah"]
                flags["open_below_prev_value"][bi] = open_px < prev["val"]
                flags["open_inside_prev_value"][bi] = prev["val"] <= open_px <= prev["vah"]
            if ib_last >= 0 and end >= ib_last:
                vals["ib_high"][bi] = ib_h
                vals["ib_low"][bi] = ib_l
                if not broke_up and bar_close[bi] > ib_h:
                    flags["ib_break_up"][bi] = True
                    broke_up = True
                if not broke_dn and bar_close[bi] < ib_l:
                    flags["ib_break_down"][bi] = True
                    broke_dn = True
            if first_last >= 0 and end >= first_last:
                flags["open_drive_up"][bi] = drive_up
                flags["open_drive_down"][bi] = drive_dn
            bi += 1
        # TPO profile of the finished day
        base, nb = _day_grid(lows[ds:de], highs[ds:de], bin_size)
        hist = np.zeros(nb)
        period = (mod[ds:de] - 555) // period_minutes
        for p in np.unique(period):
            sel = np.flatnonzero(period == p) + ds
            a = int((lows[sel].min() - base) // bin_size)
            b = int((highs[sel].max() - base) // bin_size)
            hist[a:b + 1] += 1
        poc, val, vah = _value_area(hist, value_area_pct)
        prev = {"poc": base + (poc + 0.5) * bin_size, "vah": base + (vah + 1) * bin_size, "val": base + val * bin_size,
                "high": highs[ds:de].max(), "low": lows[ds:de].min(), "close": closes[de - 1]}
    idx = bars.index
    res = {k: pd.Series(v, index=idx) for k, v in vals.items()}
    res.update({k: pd.Series(v, index=idx) for k, v in flags.items()})
    return res


VP_OUTPUTS = ["prev_poc", "prev_vah", "prev_val", "dev_poc", "dev_vah", "dev_val", "at_lvn"]
VP_PARAMS = {"bin_size": 5.0, "value_area_pct": 0.70, "lvn_ratio": 0.25}
MP_OUTPUTS = ["ib_high", "ib_low", "ib_break_up", "ib_break_down", "prev_tpo_poc", "prev_tpo_vah", "prev_tpo_val",
              "prev_day_high", "prev_day_low", "prev_day_close", "day_open", "open_above_prev_value",
              "open_below_prev_value", "open_inside_prev_value", "open_drive_up", "open_drive_down"]
MP_PARAMS = {"bin_size": 5.0, "ib_minutes": 60, "value_area_pct": 0.70, "period_minutes": 30}
