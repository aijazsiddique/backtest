"""Backtest: signals on the index bars, trades on the real option contract's 1-minute candles.

No look-ahead: a rule is evaluated on a closed bar; the trade enters at the open of the first option
1-minute candle at or after that bar's close time. Stops and targets are checked on each option candle;
when one candle touches both, the stop counts first (configurable).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np
import pandas as pd

from ..data import store
from ..data.instruments import get_underlying
from . import bars as barlib
from . import metrics
from .costs import CostModel
from .features.registry import FeatureContext, evaluate
from .spec import Strategy, resolve


def _hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


@dataclass
class DataBundle:
    underlying: str
    m1: pd.DataFrame
    bars: pd.DataFrame
    contracts: pd.DataFrame
    expiries: list
    timeframe: int
    option_loader: Callable = store.read_option
    _opt_cache: dict = field(default_factory=dict)
    _spot_by_ts: Optional[pd.DataFrame] = None
    feature_cache: dict = field(default_factory=dict)

    def option(self, expiry, strike, opt_type) -> pd.DataFrame:
        key = (pd.Timestamp(expiry).normalize(), float(strike), opt_type)
        if key not in self._opt_cache:
            df = self.option_loader(self.underlying, key[0], key[1], key[2])
            df = df.sort_values("ts").reset_index(drop=True) if len(df) else df
            self._opt_cache[key] = df
        return self._opt_cache[key]

    def spot_1m(self) -> pd.DataFrame:
        if self._spot_by_ts is None:
            self._spot_by_ts = self.m1[["ts", "high", "low", "close"]].set_index("ts")
        return self._spot_by_ts


def load_bundle(underlying: str, start, end, timeframe: int, warmup_days: int = 10) -> DataBundle:
    """warmup_days of earlier data are loaded so indicators are ready on the first real day."""
    w_start = pd.Timestamp(start) - pd.Timedelta(days=warmup_days * 7 // 5 + 3)
    idx = store.read_series(underlying, "index", w_start, end)
    fut = store.read_series(underlying, "fut", w_start, end)
    if idx.empty:
        raise ValueError(f"No {underlying} index data between {start} and {end}. Download or import data first.")
    m1, bars = barlib.build(idx, fut, timeframe)
    contracts = store.load_contracts(underlying)
    exps = sorted(pd.to_datetime(contracts["expiry"]).unique()) if len(contracts) else []
    return DataBundle(underlying=underlying, m1=m1, bars=bars, contracts=contracts, expiries=exps, timeframe=timeframe)


def compute_signals(strategy: Strategy, bundle: DataBundle, params: dict) -> tuple[np.ndarray, np.ndarray, FeatureContext]:
    u = get_underlying(strategy.underlying)
    ctx = FeatureContext(bundle.m1, bundle.bars, bundle.expiries, params, u.strike_step, bundle.feature_cache)
    long_sig = evaluate(strategy.long, ctx) if strategy.long else np.zeros(len(bundle.bars), bool)
    short_sig = evaluate(strategy.short, ctx) if strategy.short else np.zeros(len(bundle.bars), bool)
    return long_sig, short_sig, ctx


# ---- contract choice --------------------------------------------------------------------------------

def choose_expiry(bundle: DataBundle, d: pd.Timestamp, leg_expiry: str, expiry_day: str) -> Optional[pd.Timestamp]:
    d = pd.Timestamp(d).normalize()
    future = [e for e in bundle.expiries if pd.Timestamp(e) >= d]
    if not future:
        return None
    i = 0
    if pd.Timestamp(future[0]) == d:
        if expiry_day == "skip":
            return None
        if expiry_day == "use_next":
            i = 1
    if leg_expiry == "next":
        i += 1
    return pd.Timestamp(future[i]) if i < len(future) else None


def choose_strike(bundle: DataBundle, expiry, opt_type: str, spot: float, offset: int, step: int,
                  mode: str = "atm_offset", target_premium: float = 100.0, at_ts=None) -> Optional[tuple[float, dict]]:
    c = bundle.contracts
    rows = c[(pd.to_datetime(c["expiry"]) == pd.Timestamp(expiry)) & (c["opt_type"] == opt_type)]
    if rows.empty:
        return None
    strikes = np.sort(rows["strike"].to_numpy(float))
    atm = round(spot / step) * step
    if mode == "premium" and at_ts is not None:
        near = strikes[np.argsort(np.abs(strikes - atm))[:24]]
        best, best_gap = None, math.inf
        for s in near:
            df = bundle.option(expiry, s, opt_type)
            if df.empty:
                continue
            k = df["ts"].searchsorted(pd.Timestamp(at_ts))
            if k >= len(df) or df["ts"].iloc[k].normalize() != pd.Timestamp(at_ts).normalize():
                continue
            gap = abs(float(df["open"].iloc[k]) - target_premium)
            if gap < best_gap:
                best, best_gap = s, gap
        if best is None:
            return None
        row = rows[rows["strike"] == best].iloc[0].to_dict()
        return float(best), row
    sign = 1 if opt_type == "CE" else -1
    want = atm + sign * int(offset) * step
    s = float(strikes[np.argmin(np.abs(strikes - want))])
    if abs(s - want) > step * 2:  # nothing close enough in the catalog
        return None
    row = rows[rows["strike"] == s].iloc[0].to_dict()
    return s, row


# ---- simulation -----------------------------------------------------------------------------------

def run(strategy: Strategy, bundle: DataBundle, params: Optional[dict] = None, costs: Optional[CostModel] = None,
        start=None, end=None, capital: float = 100000.0, signals=None, collect_signals: bool = False) -> dict:
    params = strategy.param_values(params)
    costs = costs or CostModel()
    u = get_underlying(strategy.underlying)
    bars = bundle.bars
    if signals is None:
        long_sig, short_sig, _ = compute_signals(strategy, bundle, params)
    else:
        long_sig, short_sig = signals
    start_ts = pd.Timestamp(start) if start is not None else bars["date"].min()
    end_ts = pd.Timestamp(end) + pd.Timedelta(days=1) if end is not None else bars["date"].max() + pd.Timedelta(days=1)

    leg, ex, fl, exe = strategy.leg, strategy.exits, strategy.filters, strategy.execution
    lots = max(1, int(resolve(leg.lots, params)))
    offset = int(resolve(leg.strike_offset, params))
    target_premium = resolve(leg.target_premium, params)
    sl_v, tgt_v = resolve(ex.sl_value, params), resolve(ex.tgt_value, params)
    tr_v, tr_act = resolve(ex.trail_value, params), resolve(ex.trail_activate, params)
    max_hold = resolve(ex.max_hold_minutes, params)
    exit_mod = _hm(ex.exit_time)
    e_start, e_end = _hm(fl.entry_start), _hm(fl.entry_end)
    max_tpd = int(resolve(fl.max_trades_per_day, params))
    cooldown = resolve(fl.cooldown_minutes, params)
    max_losses = int(resolve(fl.max_losses_per_day, params))
    weekdays = set(fl.weekdays)

    close_ts = bars["close_ts"].to_numpy()
    b_close = bars["close"].to_numpy(float)
    b_date = bars["date"].to_numpy()
    in_range = (bars["date"] >= start_ts) & (bars["date"] < end_ts)
    in_range = in_range.to_numpy()

    long_times = close_ts[long_sig & in_range]
    short_times = close_ts[short_sig & in_range]

    trades: list[dict] = []
    day_count: dict = {}
    day_losses: dict = {}
    skipped: dict = {}
    busy_until = np.datetime64("1970-01-01")
    last_exit = None
    spot1 = bundle.spot_1m() if ex.sl_type == "underlying_points" or ex.tgt_type == "underlying_points" else None

    cand = np.flatnonzero((long_sig | short_sig) & in_range)
    for i in cand:
        t_sig = close_ts[i]
        if t_sig < busy_until:
            continue
        d = pd.Timestamp(b_date[i])
        mod = pd.Timestamp(t_sig).hour * 60 + pd.Timestamp(t_sig).minute
        if mod < e_start or mod > e_end or mod >= exit_mod:
            continue
        if d.weekday() not in weekdays:
            continue
        if max_tpd and day_count.get(d, 0) >= max_tpd:
            continue
        if max_losses and day_losses.get(d, 0) >= max_losses:
            continue
        if cooldown and last_exit is not None and (pd.Timestamp(t_sig) - last_exit).total_seconds() < cooldown * 60:
            continue
        if long_sig[i] and short_sig[i]:
            skipped["both_signals"] = skipped.get("both_signals", 0) + 1
            continue
        direction = "long" if long_sig[i] else "short"
        if leg.side == "buy":
            opt_type = "CE" if direction == "long" else "PE"
        else:
            opt_type = "PE" if direction == "long" else "CE"
        expiry = choose_expiry(bundle, d, leg.expiry, leg.expiry_day)
        if expiry is None:
            skipped["no_expiry"] = skipped.get("no_expiry", 0) + 1
            continue
        pick = choose_strike(bundle, expiry, opt_type, b_close[i], offset, u.strike_step, leg.strike_mode,
                             target_premium, t_sig)
        if pick is None:
            skipped["no_contract"] = skipped.get("no_contract", 0) + 1
            continue
        strike, crow = pick
        opt = bundle.option(expiry, strike, opt_type)
        if opt.empty:
            skipped["no_option_data"] = skipped.get("no_option_data", 0) + 1
            continue
        ots = opt["ts"].to_numpy()
        k0 = int(np.searchsorted(ots, np.datetime64(pd.Timestamp(t_sig))))
        if k0 >= len(ots) or pd.Timestamp(ots[k0]).normalize() != d or \
                (pd.Timestamp(ots[k0]) - pd.Timestamp(t_sig)).total_seconds() > 180:
            skipped["no_option_bar"] = skipped.get("no_option_bar", 0) + 1
            continue
        day_end = int(np.searchsorted(ots, np.datetime64(d + pd.Timedelta(days=1))))
        o_ = opt["open"].to_numpy(float)
        h_ = opt["high"].to_numpy(float)
        l_ = opt["low"].to_numpy(float)
        c_ = opt["close"].to_numpy(float)
        lot_size = int(crow.get("lot_size") or 1)
        qty = lots * lot_size
        sgn = 1 if leg.side == "buy" else -1  # +1: profit when premium rises

        def slip(px, side_buy: bool):
            s = px * exe.slippage_pct / 100.0 + exe.slippage_points
            return px + s if side_buy else max(0.05, px - s)

        entry = slip(o_[k0], leg.side == "buy")
        spot_entry = b_close[i]

        def lvl(kind, val, favourable: bool):
            if kind == "pct":
                return entry * (1 + sgn * val / 100.0) if favourable else entry * (1 - sgn * val / 100.0)
            if kind == "points":
                return entry + sgn * val if favourable else entry - sgn * val
            return None

        stop = lvl(ex.sl_type, sl_v, False)
        target = lvl(ex.tgt_type, tgt_v, True)
        best = entry
        opp_times = short_times if direction == "long" else long_times
        opp_after = opp_times[opp_times > t_sig] if ex.exit_on_opposite else np.array([], dtype=opp_times.dtype)
        next_opp = opp_after[0] if len(opp_after) else None
        exit_px, exit_k, reason = None, None, None
        mfe = mae = 0.0
        for k in range(k0, day_end):
            tsk = pd.Timestamp(ots[k])
            kmod = tsk.hour * 60 + tsk.minute
            if k > k0:
                if kmod >= exit_mod:
                    exit_px, exit_k, reason = o_[k], k, "time"
                    break
                if next_opp is not None and ots[k] >= next_opp:
                    exit_px, exit_k, reason = o_[k], k, "opposite_signal"
                    break
                if max_hold and (tsk - pd.Timestamp(ots[k0])).total_seconds() >= max_hold * 60:
                    exit_px, exit_k, reason = o_[k], k, "max_hold"
                    break
            # trailing stop from the best price seen on earlier candles
            if ex.trail_type != "none" and k > k0:
                gain = (best - entry) * sgn
                act = tr_act if ex.trail_type == "points" else entry * tr_act / 100.0
                if gain >= act:
                    dist = tr_v if ex.trail_type == "points" else best * tr_v / 100.0
                    trail = best - sgn * dist
                    if stop is None or (trail - stop) * sgn > 0:
                        stop = trail
            hit_stop = stop is not None and ((l_[k] <= stop) if sgn > 0 else (h_[k] >= stop))
            hit_tgt = target is not None and ((h_[k] >= target) if sgn > 0 else (l_[k] <= target))
            if spot1 is not None and tsk in spot1.index:
                sp = spot1.loc[tsk]
                dsg = 1 if direction == "long" else -1
                if ex.sl_type == "underlying_points":
                    hit_stop = hit_stop or ((sp["low"] <= spot_entry - sl_v) if dsg > 0 else (sp["high"] >= spot_entry + sl_v))
                if ex.tgt_type == "underlying_points":
                    hit_tgt = hit_tgt or ((sp["high"] >= spot_entry + tgt_v) if dsg > 0 else (sp["low"] <= spot_entry - tgt_v))
            fav = (h_[k] - entry) if sgn > 0 else (entry - l_[k])
            adv = (entry - l_[k]) if sgn > 0 else (h_[k] - entry)
            mfe, mae = max(mfe, fav), max(mae, adv)
            if hit_stop and hit_tgt:
                if exe.same_bar_rule == "target_first":
                    hit_stop = False
                else:
                    hit_tgt = False
            if hit_stop:
                if stop is not None and ex.sl_type in ("pct", "points") or (stop is not None and ex.trail_type != "none"):
                    gap_open = (o_[k] < stop) if sgn > 0 else (o_[k] > stop)
                    exit_px = o_[k] if (gap_open and k > k0) else stop
                else:
                    exit_px = c_[k]
                exit_k, reason = k, "stop" if ex.trail_type == "none" or stop is None else "stop_or_trail"
                break
            if hit_tgt:
                if target is not None:
                    gap_open = (o_[k] > target) if sgn > 0 else (o_[k] < target)
                    exit_px = o_[k] if (gap_open and k > k0) else target
                else:
                    exit_px = c_[k]
                exit_k, reason = k, "target"
                break
            best = max(best, h_[k]) if sgn > 0 else min(best, l_[k])
        if exit_px is None:
            exit_k = day_end - 1
            exit_px, reason = c_[exit_k], "day_end"
        exit_fill = slip(exit_px, leg.side != "buy")
        x_ts = pd.Timestamp(ots[exit_k])
        # time/opposite/max-hold exits happen at the candle's open; stop/target/day-end during or after it
        x_known = x_ts if reason in ("time", "opposite_signal", "max_hold") else x_ts + pd.Timedelta(minutes=1)
        gross = (exit_fill - entry) * qty * sgn
        c_entry = costs.order_cost(d, u.exchange, leg.side, entry, qty)
        c_exit = costs.order_cost(d, u.exchange, "sell" if leg.side == "buy" else "buy", exit_fill, qty)
        net = gross - c_entry - c_exit
        trades.append({
            "n": len(trades) + 1, "direction": direction, "side": leg.side, "opt_type": opt_type,
            "strike": strike, "expiry": str(pd.Timestamp(expiry).date()),
            "symbol": crow.get("trading_symbol") or f"{u.name} {int(strike)} {opt_type}",
            "signal_time": str(pd.Timestamp(t_sig)), "entry_time": str(pd.Timestamp(ots[k0])),
            "entry_price": round(float(entry), 2), "exit_time": str(x_ts), "exit_price": round(float(exit_fill), 2),
            "lots": lots, "lot_size": lot_size, "qty": qty, "gross_pnl": round(float(gross), 2),
            "costs": round(float(c_entry + c_exit), 2), "net_pnl": round(float(net), 2), "exit_reason": reason,
            "hold_minutes": round((x_ts - pd.Timestamp(ots[k0])).total_seconds() / 60, 1),
            "spot_at_signal": round(float(spot_entry), 2), "mfe": round(float(mfe), 2), "mae": round(float(mae), 2),
        })
        day_count[d] = day_count.get(d, 0) + 1
        if net <= 0:
            day_losses[d] = day_losses.get(d, 0) + 1
        last_exit = x_ts
        busy_until = np.datetime64(x_known)

    out = {"trades": trades, "metrics": metrics.compute(trades, capital), "skipped": skipped,
           "params": params, "signals": {"long": int((long_sig & in_range).sum()), "short": int((short_sig & in_range).sum())}}
    if collect_signals:
        out["signal_times"] = {"long": [str(pd.Timestamp(t)) for t in long_times],
                               "short": [str(pd.Timestamp(t)) for t in short_times]}
    return out
