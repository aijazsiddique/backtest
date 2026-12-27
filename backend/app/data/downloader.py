"""History download from Upstox (index, near-month futures, option contracts near the money) and CSV import."""
from __future__ import annotations

import io
import math
from typing import Callable, Optional

import pandas as pd

from ..brokers.upstox import Upstox
from . import store
from .instruments import get_underlying

Progress = Callable[[int, int, str], None]


def _noop(*_a):
    return None


def download_upstox(b: Upstox, underlying: str, start, end, strikes_each_side: int = 10,
                    with_options: bool = True, with_futures: bool = True, days_before_expiry: int = 8,
                    progress: Progress = _noop, should_stop: Callable[[], bool] = lambda: False) -> dict:
    u = get_underlying(underlying)
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    summary = {"index_bars": 0, "futures_bars": 0, "option_contracts": 0, "option_bars": 0, "expiries": 0,
               "warnings": []}

    progress(0, 1, "Downloading index candles")
    idx = b.candles(u.upstox_index_key, start, end, 1)
    summary["index_bars"] = store.write_series(u.name, "index", idx)
    idx_all = store.read_series(u.name, "index", start - pd.Timedelta(days=20), end)
    if idx_all.empty:
        summary["warnings"].append("No index data came back; check the date range (Upstox minute data starts Jan 2022)")
        return summary

    exps = [pd.Timestamp(e) for e in b.expired_expiries(u.upstox_index_key)]
    exps = sorted(e for e in exps if start <= e <= end + pd.Timedelta(days=days_before_expiry + 7))
    summary["expiries"] = len(exps)
    total = len(exps) * (2 if with_futures else 1)
    done = 0

    # near-month futures: each monthly contract covers the days after the previous monthly expiry
    if with_futures:
        prev_month_exp = start - pd.Timedelta(days=1)
        for e in exps:
            if should_stop():
                break
            done += 1
            progress(done, total, f"Futures for expiry {e:%d %b %Y}")
            try:
                futs = b.expired_future_contracts(u.upstox_index_key, f"{e:%Y-%m-%d}")
            except Exception as ex:  # weekly expiries have no futures
                futs = []
                if "UDAPI" not in str(ex):
                    summary["warnings"].append(f"futures {e.date()}: {ex}")
            if not futs:
                continue
            fk = futs[0].get("instrument_key")
            seg_start = max(start, prev_month_exp + pd.Timedelta(days=1))
            if fk and seg_start <= e:
                f = b.expired_candles(fk, seg_start, min(e, end))
                summary["futures_bars"] += store.write_series(u.name, "fut", f)
            prev_month_exp = e

    if with_options:
        for e in exps:
            if should_stop():
                break
            done += 1
            progress(done, total, f"Options for expiry {e:%d %b %Y}")
            w_start = max(start, e - pd.Timedelta(days=days_before_expiry))
            w_end = min(end, e)
            if w_start > w_end:
                continue
            win = idx_all[(idx_all["ts"] >= w_start) & (idx_all["ts"] < w_end + pd.Timedelta(days=1))]
            if win.empty:
                continue
            lo = math.floor(win["low"].min() / u.strike_step) * u.strike_step - strikes_each_side * u.strike_step
            hi = math.ceil(win["high"].max() / u.strike_step) * u.strike_step + strikes_each_side * u.strike_step
            try:
                contracts = b.expired_option_contracts(u.upstox_index_key, f"{e:%Y-%m-%d}")
            except Exception as ex:
                summary["warnings"].append(f"options {e.date()}: {ex}")
                continue
            rows = []
            for c in contracts:
                k = float(c.get("strike_price") or 0)
                if not (lo <= k <= hi):
                    continue
                ot = (c.get("instrument_type") or "").upper()
                if ot not in ("CE", "PE"):
                    continue
                df = b.expired_candles(c["instrument_key"], w_start, w_end)
                summary["option_bars"] += store.write_option(u.name, e, k, ot, df) if len(df) else 0
                rows.append({"expiry": e, "strike": k, "opt_type": ot, "instrument_key": c["instrument_key"],
                             "lot_size": int(c.get("lot_size") or 0), "trading_symbol": c.get("trading_symbol"),
                             "source": "upstox"})
            summary["option_contracts"] += len(rows)
            store.save_contracts(u.name, pd.DataFrame(rows))
    progress(total, total, "Done")
    return summary


def download_recent_upstox(b: Upstox, underlying: str, start, end, strikes_each_side: int = 10,
                           progress: Progress = _noop) -> dict:
    """Days after the last expired contract: index, current near-month futures and live option contracts."""
    u = get_underlying(underlying)
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    out = {"index_bars": 0, "futures_bars": 0, "option_bars": 0, "option_contracts": 0}
    idx = b.candles(u.upstox_index_key, start, end, 1)
    out["index_bars"] = store.write_series(u.name, "index", idx)
    try:
        futs = sorted(b.futures(u.exchange, u.name), key=lambda x: x.get("expiry", 0))
        if futs:
            f = b.candles(futs[0]["instrument_key"], start, end, 1)
            out["futures_bars"] = store.write_series(u.name, "fut", f)
    except Exception:
        pass
    if idx.empty:
        return out
    lo = math.floor(idx["low"].min() / u.strike_step) * u.strike_step - strikes_each_side * u.strike_step
    hi = math.ceil(idx["high"].max() / u.strike_step) * u.strike_step + strikes_each_side * u.strike_step
    contracts = b.option_contracts(u.upstox_index_key)
    exps = sorted({c.get("expiry") for c in contracts if c.get("expiry")})[:2]
    rows = []
    sel = [c for c in contracts if c.get("expiry") in exps and lo <= float(c.get("strike_price") or 0) <= hi]
    for n, c in enumerate(sel):
        progress(n + 1, len(sel), f"{c.get('trading_symbol')}")
        k = float(c["strike_price"])
        ot = c.get("instrument_type", "").upper()
        e = pd.Timestamp(c["expiry"]).normalize()
        df = b.candles(c["instrument_key"], start, end, 1)
        out["option_bars"] += store.write_option(u.name, e, k, ot, df) if len(df) else 0
        rows.append({"expiry": e, "strike": k, "opt_type": ot, "instrument_key": c["instrument_key"],
                     "lot_size": int(c.get("lot_size") or 0), "trading_symbol": c.get("trading_symbol"),
                     "source": "upstox"})
    out["option_contracts"] = len(rows)
    store.save_contracts(u.name, pd.DataFrame(rows))
    return out


def import_csv(underlying: str, kind: str, content: bytes, lot_size: Optional[int] = None) -> dict:
    """kind = index | fut | option. Columns: ts (or date+time), open, high, low, close, volume, [oi];
    option files also need expiry, strike, opt_type (CE/PE) columns and can hold many contracts."""
    df = pd.read_csv(io.BytesIO(content))
    df.columns = [c.strip().lower() for c in df.columns]
    if "ts" not in df.columns:
        for alt in ("datetime", "timestamp", "date_time"):
            if alt in df.columns:
                df = df.rename(columns={alt: "ts"})
                break
    if "ts" not in df.columns and {"date", "time"} <= set(df.columns):
        df["ts"] = df["date"].astype(str) + " " + df["time"].astype(str)
    need = {"ts", "open", "high", "low", "close"}
    if not need <= set(df.columns):
        raise ValueError(f"CSV needs columns {sorted(need)} (got {list(df.columns)})")
    if kind in ("index", "fut"):
        n = store.write_series(underlying, kind, df)
        return {"rows": int(len(df)), "stored": n}
    if not {"expiry", "strike", "opt_type"} <= set(df.columns):
        raise ValueError("Option CSV needs expiry, strike and opt_type columns")
    rows, bars = [], 0
    for (e, k, ot), part in df.groupby(["expiry", "strike", "opt_type"]):
        e = pd.Timestamp(e).normalize()
        bars += store.write_option(underlying, e, float(k), str(ot).upper(), part)
        ls = int(part["lot_size"].iloc[0]) if "lot_size" in part.columns else int(lot_size or 0)
        rows.append({"expiry": e, "strike": float(k), "opt_type": str(ot).upper(), "instrument_key": None,
                     "lot_size": ls, "trading_symbol": f"{underlying} {int(float(k))} {str(ot).upper()} {e:%d %b %y}".upper(),
                     "source": "csv"})
    store.save_contracts(underlying, pd.DataFrame(rows))
    return {"rows": int(len(df)), "contracts": len(rows), "stored": bars}
