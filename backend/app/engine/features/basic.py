"""Price, time and TA-Lib features."""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

try:
    import talib
    from talib import abstract as ta_abstract
except Exception:  # pragma: no cover - TA-Lib is a hard dependency in the image
    talib = None
    ta_abstract = None


PRICE_OUTPUTS = ["open", "high", "low", "close", "volume", "hl2", "hlc3", "vwap", "f_close", "change_pct",
                 "or_high", "or_low", "day_high", "day_low", "bar_range"]
PRICE_PARAMS = {"opening_range_minutes": 15}


def price(m1: pd.DataFrame, bars: pd.DataFrame, opening_range_minutes: int = 15) -> dict[str, pd.Series]:
    idx = bars.index
    o, h, l, c = (bars[k] for k in ("open", "high", "low", "close"))
    out = {"open": o, "high": h, "low": l, "close": c, "volume": bars["volume"], "hl2": (h + l) / 2,
           "hlc3": (h + l + c) / 3, "f_close": bars["f_close"], "bar_range": h - l,
           "change_pct": c.pct_change() * 100}
    # session VWAP: index typical price weighted by futures volume (time-weighted when no volume)
    tp = (m1["high"] + m1["low"] + m1["close"]) / 3
    w = m1["volume"].where(m1["volume"] > 0, 1.0)
    num = (tp * w).groupby(m1["date"]).cumsum()
    den = w.groupby(m1["date"]).cumsum()
    vw1 = (num / den).to_numpy()
    out["vwap"] = pd.Series(vw1[bars["i1_end"].to_numpy(int)], index=idx)
    # running day high/low and the opening range (known once the range is over)
    dh = m1.groupby("date")["high"].cummax().to_numpy()
    dl = m1.groupby("date")["low"].cummin().to_numpy()
    out["day_high"] = pd.Series(dh[bars["i1_end"].to_numpy(int)], index=idx)
    out["day_low"] = pd.Series(dl[bars["i1_end"].to_numpy(int)], index=idx)
    orm = m1["mod"] < 555 + int(opening_range_minutes)
    orh = m1[orm].groupby("date")["high"].max()
    orl = m1[orm].groupby("date")["low"].min()
    known = bars["close_ts"] >= bars["date"] + pd.Timedelta(minutes=555 + int(opening_range_minutes))
    out["or_high"] = bars["date"].map(orh).where(known)
    out["or_low"] = bars["date"].map(orl).where(known)
    for k in out:
        out[k] = pd.Series(np.asarray(out[k], dtype=float), index=idx)
    return out


TIME_OUTPUTS = ["minute_of_day", "weekday", "days_to_expiry", "is_expiry_day", "bar_of_day"]


def time_features(bars: pd.DataFrame, expiries: list[pd.Timestamp]) -> dict[str, pd.Series]:
    idx = bars.index
    mod = bars["close_ts"].dt.hour * 60 + bars["close_ts"].dt.minute
    out = {"minute_of_day": mod.astype(float), "weekday": bars["date"].dt.day_of_week.astype(float),
           "bar_of_day": bars.groupby("date").cumcount().astype(float)}
    if expiries:
        exps = np.array(sorted(pd.to_datetime(expiries).normalize()), dtype="datetime64[ns]")
        d = bars["date"].to_numpy(dtype="datetime64[ns]")
        pos = np.searchsorted(exps, d, side="left")
        valid = pos < len(exps)
        nxt = np.where(valid, exps[np.minimum(pos, len(exps) - 1)], np.datetime64("NaT"))
        dte = (nxt - d).astype("timedelta64[D]").astype(float)
        dte[~valid] = np.nan
        out["days_to_expiry"] = pd.Series(dte, index=idx)
        out["is_expiry_day"] = pd.Series(dte == 0, index=idx).astype(float)
    else:
        out["days_to_expiry"] = pd.Series(np.nan, index=idx)
        out["is_expiry_day"] = pd.Series(0.0, index=idx)
    return {k: pd.Series(v.to_numpy() if hasattr(v, "to_numpy") else v, index=idx) for k, v in out.items()}


# ---- TA-Lib ---------------------------------------------------------------------------------------

@lru_cache(maxsize=None)
def talib_catalog() -> list[dict]:
    if ta_abstract is None:
        return []
    out = []
    for group, names in talib.get_function_groups().items():
        for name in names:
            info = ta_abstract.Function(name).info
            params = {}
            for k, v in info.get("parameters", {}).items():
                params[k] = v
            out.append({"name": name, "group": group, "display": info.get("display_name", name),
                        "inputs": list(info.get("input_names", {}).values()),
                        "params": params, "outputs": list(info.get("output_names", []))})
    return sorted(out, key=lambda r: (r["group"], r["name"]))


def talib_feature(bars: pd.DataFrame, name: str, params: dict) -> dict[str, pd.Series]:
    if ta_abstract is None:
        raise RuntimeError("TA-Lib is not installed")
    fn = ta_abstract.Function(name.upper())
    clean = {}
    for k, v in (params or {}).items():
        if k in fn.info.get("parameters", {}):
            default = fn.info["parameters"][k]
            clean[k] = int(round(float(v))) if isinstance(default, int) else float(v)
    fn.parameters = clean
    inputs = {"open": bars["open"].to_numpy(float), "high": bars["high"].to_numpy(float),
              "low": bars["low"].to_numpy(float), "close": bars["close"].to_numpy(float),
              "volume": bars["volume"].to_numpy(float)}
    res = fn(inputs)
    outs = fn.info["output_names"]
    if isinstance(res, np.ndarray):
        res = [res]
    return {o: pd.Series(np.asarray(r, dtype=float), index=bars.index) for o, r in zip(outs, res)}
