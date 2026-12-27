"""Build the bar table the strategy works on: index prices + futures volume, resampled to the
strategy timeframe, anchored at 09:15 each session."""
from __future__ import annotations

import numpy as np
import pandas as pd

SESSION_OPEN_MIN = 9 * 60 + 15
SESSION_CLOSE_MIN = 15 * 60 + 30


def merge_index_fut(idx: pd.DataFrame, fut: pd.DataFrame) -> pd.DataFrame:
    """1-minute table: index OHLC, futures OHLC (f_*) and futures volume.
    When there is no futures data, volume is 0 and f_* copy the index."""
    m = idx[["ts", "open", "high", "low", "close"]].copy()
    if fut is not None and len(fut):
        f = fut[["ts", "open", "high", "low", "close", "volume"]].rename(
            columns={"open": "f_open", "high": "f_high", "low": "f_low", "close": "f_close"})
        m = m.merge(f, on="ts", how="left")
        for c in ("f_open", "f_high", "f_low", "f_close"):
            m[c] = m[c].fillna(m[c.replace("f_", "")])
        m["volume"] = m["volume"].fillna(0.0)
    else:
        for c in ("open", "high", "low", "close"):
            m["f_" + c] = m[c]
        m["volume"] = 0.0
    m = m.sort_values("ts").reset_index(drop=True)
    return m


def add_session_fields(m: pd.DataFrame) -> pd.DataFrame:
    m = m.copy()
    m["date"] = m["ts"].dt.normalize()
    m["mod"] = m["ts"].dt.hour * 60 + m["ts"].dt.minute  # minute of day
    m = m[(m["mod"] >= SESSION_OPEN_MIN) & (m["mod"] < SESSION_CLOSE_MIN)].reset_index(drop=True)
    return m


def resample(m1: pd.DataFrame, tf: int) -> pd.DataFrame:
    """m1 must have session fields. Returns bars with ts (start), close_ts (when the bar is known),
    OHLC, f_OHLC, volume, date, and i1_start/i1_end (row range into m1)."""
    m1 = m1.reset_index(drop=True)
    if tf == 1:
        out = m1.copy()
        out["close_ts"] = out["ts"] + pd.Timedelta(minutes=1)
        out["i1_start"] = np.arange(len(out))
        out["i1_end"] = np.arange(len(out))
        return out
    bucket = (m1["mod"] - SESSION_OPEN_MIN) // tf
    key = m1["date"].astype("int64") // 60_000_000_000 * 0 + m1["date"].astype("int64")  # date as int
    g = m1.groupby([key, bucket], sort=True)
    pos = pd.Series(np.arange(len(m1)), index=m1.index)
    out = pd.DataFrame({
        "ts": g["ts"].first(),
        "open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(), "close": g["close"].last(),
        "f_open": g["f_open"].first(), "f_high": g["f_high"].max(), "f_low": g["f_low"].min(),
        "f_close": g["f_close"].last(),
        "volume": g["volume"].sum(),
        "date": g["date"].first(),
        "mod": g["mod"].first(),
        "i1_start": pos.groupby([key, bucket]).first(),
        "i1_end": pos.groupby([key, bucket]).last(),
    }).reset_index(drop=True)
    last_ts = m1["ts"].to_numpy()[out["i1_end"].to_numpy()]
    out["close_ts"] = pd.to_datetime(last_ts) + pd.Timedelta(minutes=1)
    return out


def build(idx: pd.DataFrame, fut: pd.DataFrame, tf: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    m1 = add_session_fields(merge_index_fut(idx, fut))
    return m1, resample(m1, tf)
