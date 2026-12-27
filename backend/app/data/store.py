"""Candle store on disk: Parquet files, one folder per underlying.

Layout (all times are IST wall-clock, tz-naive):
  candles/<UND>/index/<YYYY-MM>.parquet         index spot 1-minute bars
  candles/<UND>/fut/<YYYY-MM>.parquet           near-month futures 1-minute bars (continuous)
  candles/<UND>/opt/<YYYY-MM-DD>/<strike>_<CE|PE>.parquet   one file per option contract
  candles/<UND>/contracts.parquet               option contract catalog (expiry, strike, type, key, lot size)
"""
from __future__ import annotations

import threading
from datetime import date
from functools import lru_cache
from pathlib import Path

import pandas as pd

from ..config import settings

COLS = ["ts", "open", "high", "low", "close", "volume", "oi"]
CONTRACT_COLS = ["expiry", "strike", "opt_type", "instrument_key", "lot_size", "trading_symbol", "source"]
_lock = threading.Lock()


def _root(und: str) -> Path:
    return settings.candles_dir / und.upper()


def _norm(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in COLS:
        if c not in df.columns:
            df[c] = 0.0 if c in ("volume", "oi") else pd.NA
    df = df[COLS]
    df["ts"] = pd.to_datetime(df["ts"])
    if getattr(df["ts"].dt, "tz", None) is not None:
        df["ts"] = df["ts"].dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    for c in ("open", "high", "low", "close", "volume", "oi"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    df = df.dropna(subset=["open", "high", "low", "close"])
    df = df.drop_duplicates("ts", keep="last").sort_values("ts").reset_index(drop=True)
    return df


def _merge_write(path: Path, df: pd.DataFrame) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    df = _norm(df)
    with _lock:
        if path.exists():
            old = pd.read_parquet(path)
            df = _norm(pd.concat([old, df], ignore_index=True))
        tmp = path.with_suffix(".tmp")
        df.to_parquet(tmp, index=False)
        tmp.replace(path)
    _cached_read.cache_clear()
    return len(df)


def write_series(und: str, kind: str, df: pd.DataFrame) -> int:
    """kind: index | fut. Splits by month."""
    if df.empty:
        return 0
    df = _norm(df)
    n = 0
    for month, part in df.groupby(df["ts"].dt.strftime("%Y-%m")):
        n += _merge_write(_root(und) / kind / f"{month}.parquet", part)
    return n


def option_path(und: str, expiry: date | str, strike: float, opt_type: str) -> Path:
    exp = pd.Timestamp(expiry).strftime("%Y-%m-%d")
    s = int(strike) if float(strike).is_integer() else strike
    return _root(und) / "opt" / exp / f"{s}_{opt_type.upper()}.parquet"


def write_option(und: str, expiry, strike: float, opt_type: str, df: pd.DataFrame) -> int:
    if df.empty:
        return 0
    return _merge_write(option_path(und, expiry, strike, opt_type), df)


@lru_cache(maxsize=4096)
def _cached_read(path_str: str, mtime: float) -> pd.DataFrame:  # mtime busts the cache on change
    return pd.read_parquet(path_str)


def _read(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=COLS)
    return _cached_read(str(path), path.stat().st_mtime)


def read_series(und: str, kind: str, start=None, end=None) -> pd.DataFrame:
    folder = _root(und) / kind
    if not folder.exists():
        return pd.DataFrame(columns=COLS)
    files = sorted(folder.glob("*.parquet"))
    if start is not None:
        s = pd.Timestamp(start).strftime("%Y-%m")
        files = [f for f in files if f.stem >= s]
    if end is not None:
        e = pd.Timestamp(end).strftime("%Y-%m")
        files = [f for f in files if f.stem <= e]
    if not files:
        return pd.DataFrame(columns=COLS)
    df = pd.concat([_read(f) for f in files], ignore_index=True)
    if start is not None:
        df = df[df["ts"] >= pd.Timestamp(start)]
    if end is not None:
        df = df[df["ts"] < pd.Timestamp(end) + pd.Timedelta(days=1)]
    return df.reset_index(drop=True)


def read_option(und: str, expiry, strike: float, opt_type: str) -> pd.DataFrame:
    return _read(option_path(und, expiry, strike, opt_type))


# ---- contract catalog -------------------------------------------------------------------------

def contracts_path(und: str) -> Path:
    return _root(und) / "contracts.parquet"


def save_contracts(und: str, rows: pd.DataFrame) -> int:
    if rows.empty:
        return 0
    rows = rows.copy()
    for c in CONTRACT_COLS:
        if c not in rows.columns:
            rows[c] = None
    rows = rows[CONTRACT_COLS]
    rows["expiry"] = pd.to_datetime(rows["expiry"]).dt.normalize()
    rows["strike"] = rows["strike"].astype(float)
    rows["opt_type"] = rows["opt_type"].str.upper()
    path = contracts_path(und)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        if path.exists():
            rows = pd.concat([pd.read_parquet(path), rows], ignore_index=True)
        rows = rows.drop_duplicates(["expiry", "strike", "opt_type"], keep="last").sort_values(
            ["expiry", "strike", "opt_type"]
        )
        rows.to_parquet(path, index=False)
    _cached_read.cache_clear()
    return len(rows)


def load_contracts(und: str) -> pd.DataFrame:
    path = contracts_path(und)
    if not path.exists():
        return pd.DataFrame(columns=CONTRACT_COLS)
    return _read(path)


def expiries(und: str) -> list[pd.Timestamp]:
    c = load_contracts(und)
    if c.empty:
        return []
    return sorted(pd.to_datetime(c["expiry"]).unique())


def coverage(und: str) -> dict:
    """Short summary for the Data page."""
    out = {"underlying": und}
    for kind in ("index", "fut"):
        folder = _root(und) / kind
        files = sorted(folder.glob("*.parquet")) if folder.exists() else []
        if files:
            first = _read(files[0])
            last = _read(files[-1])
            out[kind] = {
                "from": str(first["ts"].min()) if len(first) else None,
                "to": str(last["ts"].max()) if len(last) else None,
                "months": len(files),
            }
        else:
            out[kind] = None
    optdir = _root(und) / "opt"
    exps = sorted(p.name for p in optdir.iterdir()) if optdir.exists() else []
    out["options"] = {
        "expiries_with_data": len(exps),
        "first_expiry": exps[0] if exps else None,
        "last_expiry": exps[-1] if exps else None,
        "contracts": sum(len(list((optdir / e).glob("*.parquet"))) for e in exps),
    }
    return out
