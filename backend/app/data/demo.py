"""Synthetic demo data so every screen works before broker keys are in.

The numbers are made up (random walk + Black-Scholes premiums). They are labelled "demo" everywhere
and must never be used to judge a strategy.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import store
from .instruments import get_underlying


def _norm_cdf(x: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + np.vectorize(math.erf)(x / math.sqrt(2.0)))


def bs_price(spot, strike, t_years, vol, opt_type: str, r: float = 0.065) -> np.ndarray:
    spot = np.asarray(spot, dtype=float)
    t = np.maximum(np.asarray(t_years, dtype=float), 1e-6)
    d1 = (np.log(spot / strike) + (r + 0.5 * vol * vol) * t) / (vol * np.sqrt(t))
    d2 = d1 - vol * np.sqrt(t)
    if opt_type == "CE":
        p = spot * _norm_cdf(d1) - strike * np.exp(-r * t) * _norm_cdf(d2)
    else:
        p = strike * np.exp(-r * t) * _norm_cdf(-d2) - spot * _norm_cdf(-d1)
    return np.maximum(p, 0.05)


def _trading_days(start: str, n: int) -> list[pd.Timestamp]:
    days = pd.bdate_range(start=start, periods=n)
    return list(days)


def generate(und: str = "NIFTY", start: str = "2026-06-01", days: int = 60, seed: int = 7,
             strikes_each_side: int = 12) -> dict:
    u = get_underlying(und)
    rng = np.random.default_rng(seed)
    spot0 = 24500.0 if u.name == "NIFTY" else 80500.0
    lot = 75 if u.name == "NIFTY" else 20
    expiry_weekday = 1 if u.name == "NIFTY" else 3  # Tue / Thu (demo only)
    tdays = _trading_days(start, days)
    minutes = pd.timedelta_range("09:15:00", "15:29:00", freq="1min")

    idx_rows = []
    price = spot0
    vol_daily = 0.009
    for d in tdays:
        gap = rng.normal(0, 0.003)
        price *= math.exp(gap)
        drift = rng.normal(0, 0.0004)
        per_min = vol_daily / math.sqrt(len(minutes))
        rets = rng.normal(drift / len(minutes), per_min, len(minutes))
        # a little intraday trend persistence so indicators have something to find
        rets = pd.Series(rets).rolling(5, min_periods=1).mean().to_numpy() * 1.8
        closes = price * np.exp(np.cumsum(rets))
        opens = np.concatenate([[price], closes[:-1]])
        wig = np.abs(rng.normal(0, per_min * 0.6, len(minutes))) * closes
        highs = np.maximum(opens, closes) + wig
        lows = np.minimum(opens, closes) - wig
        ts = d + minutes
        idx_rows.append(pd.DataFrame({"ts": ts, "open": opens, "high": highs, "low": lows, "close": closes,
                                      "volume": 0.0, "oi": 0.0}))
        price = closes[-1]
    idx = pd.concat(idx_rows, ignore_index=True)
    store.write_series(u.name, "index", idx)

    # futures: index + small basis, U-shaped intraday volume
    mins_of_day = (idx["ts"].dt.hour * 60 + idx["ts"].dt.minute - 555).to_numpy()
    ushape = 1.0 + 2.5 * ((mins_of_day - 187) / 187.0) ** 2
    base_vol = 6000 if u.name == "NIFTY" else 400
    fut = idx.copy()
    basis = 1.0006
    for c in ("open", "high", "low", "close"):
        fut[c] = fut[c] * basis
    moves = np.abs(np.diff(np.concatenate([[fut["close"].iloc[0]], fut["close"].to_numpy()])))
    fut["volume"] = np.round(base_vol * ushape * (0.6 + rng.random(len(fut))) * (1 + moves / (moves.mean() + 1e-9)))
    store.write_series(u.name, "fut", fut)

    # weekly expiries covering the period
    all_days = pd.bdate_range(tdays[0], tdays[-1] + pd.Timedelta(days=10))
    exps = [d for d in all_days if d.weekday() == expiry_weekday]
    contracts = []
    for exp in exps:
        window = idx[(idx["ts"] < exp + pd.Timedelta(days=1)) & (idx["ts"] >= exp - pd.Timedelta(days=7))]
        if window.empty:
            continue
        lo = math.floor(window["low"].min() / u.strike_step) * u.strike_step - strikes_each_side * u.strike_step
        hi = math.ceil(window["high"].max() / u.strike_step) * u.strike_step + strikes_each_side * u.strike_step
        exp_ts = exp + pd.Timedelta(hours=15, minutes=30)
        t_years = ((exp_ts - window["ts"]).dt.total_seconds() / (365 * 24 * 3600)).to_numpy()
        iv = 0.12 + 0.02 * rng.random()
        for strike in range(int(lo), int(hi) + 1, u.strike_step):
            for ot in ("CE", "PE"):
                c = bs_price(window["close"].to_numpy(), strike, t_years, iv, ot)
                o = bs_price(window["open"].to_numpy(), strike, t_years, iv, ot)
                hi_p = bs_price(window["high" if ot == "CE" else "low"].to_numpy(), strike, t_years, iv, ot)
                lo_p = bs_price(window["low" if ot == "CE" else "high"].to_numpy(), strike, t_years, iv, ot)
                df = pd.DataFrame({"ts": window["ts"].to_numpy(), "open": np.round(o, 2),
                                   "high": np.round(np.maximum.reduce([o, c, hi_p]), 2),
                                   "low": np.round(np.minimum.reduce([o, c, lo_p]), 2),
                                   "close": np.round(c, 2), "volume": np.round(rng.random(len(window)) * 5000),
                                   "oi": 0.0})
                store.write_option(u.name, exp, strike, ot, df)
                contracts.append({"expiry": exp, "strike": float(strike), "opt_type": ot,
                                  "instrument_key": f"DEMO|{u.name}|{exp:%Y%m%d}|{strike}|{ot}",
                                  "lot_size": lot, "trading_symbol": f"{u.name} {strike} {ot} {exp:%d %b %y}".upper(),
                                  "source": "demo"})
    store.save_contracts(u.name, pd.DataFrame(contracts))
    return {"underlying": u.name, "days": len(tdays), "expiries": len(exps), "contracts": len(contracts)}
