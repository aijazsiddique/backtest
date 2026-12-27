"""Parameter search with an out-of-sample check, plus walk-forward analysis."""
from __future__ import annotations

import itertools
import math
from typing import Callable, Optional

import numpy as np
import pandas as pd

from . import backtest, metrics
from .costs import CostModel
from .spec import Strategy

OBJECTIVES = {
    "net_pnl": "Net P&L",
    "profit_factor": "Profit factor",
    "sharpe": "Sharpe",
    "calmar": "Calmar",
    "expectancy": "Expectancy per trade",
    "win_rate": "Win rate",
}


def _score(m: dict, objective: str, min_trades: int) -> float:
    if m["trades"] < min_trades:
        return -1e12 + m["trades"]  # rank below every valid result
    v = float(m.get(objective, 0.0))
    if objective == "profit_factor" and v >= 999:
        v = 10.0
    return v


def _grid(space: dict) -> list[dict]:
    axes = []
    for name, sp in space.items():
        lo, hi, step = float(sp["min"]), float(sp["max"]), float(sp.get("step") or 1)
        n = int(math.floor((hi - lo) / step + 1e-9)) + 1
        vals = [round(lo + i * step, 10) for i in range(n)]
        axes.append([(name, v) for v in vals])
    return [dict(c) for c in itertools.product(*axes)] if axes else [{}]


def split_dates(bundle: backtest.DataBundle, start, end, train_fraction: float):
    days = sorted(d for d in bundle.bars["date"].unique() if pd.Timestamp(start) <= d <= pd.Timestamp(end))
    if len(days) < 4:
        raise ValueError("Need at least 4 trading days for an optimization")
    cut = max(1, min(len(days) - 1, int(len(days) * train_fraction)))
    return pd.Timestamp(days[0]), pd.Timestamp(days[cut - 1]), pd.Timestamp(days[cut]), pd.Timestamp(days[-1])


def optimize(strategy: Strategy, bundle: backtest.DataBundle, start, end, space: dict, method: str = "grid",
             n_trials: int = 100, objective: str = "net_pnl", min_trades: int = 10, train_fraction: float = 0.7,
             costs: Optional[CostModel] = None, capital: float = 100000.0, top_n: int = 20,
             progress: Optional[Callable[[int, int], None]] = None, seed: int = 42,
             should_stop: Optional[Callable[[], bool]] = None) -> dict:
    costs = costs or CostModel()
    tr_s, tr_e, te_s, te_e = split_dates(bundle, start, end, train_fraction)
    has_test = train_fraction < 0.999
    trials: list[dict] = []

    def evaluate(p: dict) -> dict:
        r = backtest.run(strategy, bundle, params=p, costs=costs, start=tr_s, end=tr_e if has_test else te_e,
                         capital=capital)
        m = r["metrics"]
        row = {"params": r["params"], "train": m, "score": _score(m, objective, min_trades)}
        trials.append(row)
        return row

    if method == "grid":
        combos = _grid(space)
        if len(combos) > 5000:
            raise ValueError(f"The grid has {len(combos)} combinations; narrow the ranges or use smart search")
        for i, p in enumerate(combos):
            if should_stop and should_stop():
                break
            evaluate(p)
            if progress:
                progress(i + 1, len(combos))
    else:
        import optuna

        optuna.logging.set_verbosity(optuna.logging.WARNING)
        sampler = optuna.samplers.TPESampler(seed=seed)
        study = optuna.create_study(direction="maximize", sampler=sampler)
        ints = {p.name: p.is_int for p in strategy.params}

        def obj(trial):
            p = {}
            for name, sp in space.items():
                lo, hi = float(sp["min"]), float(sp["max"])
                step = sp.get("step")
                if ints.get(name, True):
                    p[name] = trial.suggest_int(name, int(lo), int(hi), step=int(step or 1))
                else:
                    p[name] = trial.suggest_float(name, lo, hi, step=float(step) if step else None)
            return evaluate(p)["score"]

        for i in range(int(n_trials)):
            if should_stop and should_stop():
                break
            study.optimize(obj, n_trials=1)
            if progress:
                progress(i + 1, int(n_trials))

    trials.sort(key=lambda r: r["score"], reverse=True)
    # de-duplicate (optuna can repeat a point)
    seen, uniq = set(), []
    for t in trials:
        k = tuple(sorted(t["params"].items()))
        if k not in seen:
            seen.add(k)
            uniq.append(t)
    top = uniq[:top_n]
    if has_test:
        for t in top:
            r = backtest.run(strategy, bundle, params=t["params"], costs=costs, start=te_s, end=te_e, capital=capital)
            t["test"] = r["metrics"]
    names = list(space.keys())
    return {
        "objective": objective,
        "periods": {"train": [str(tr_s.date()), str(tr_e.date())],
                    "test": [str(te_s.date()), str(te_e.date())] if has_test else None},
        "evaluated": len(trials),
        "top": top,
        "all": [{"params": t["params"], "score": t["score"] if t["score"] > -1e11 else None,
                 "trades": t["train"]["trades"], "net_pnl": t["train"]["net_pnl"]} for t in uniq[:2000]],
        "param_names": names,
    }


def walk_forward(strategy: Strategy, bundle: backtest.DataBundle, start, end, space: dict, train_days: int = 60,
                 test_days: int = 20, method: str = "optuna", n_trials: int = 40, objective: str = "net_pnl",
                 min_trades: int = 5, costs: Optional[CostModel] = None, capital: float = 100000.0,
                 progress: Optional[Callable[[int, int], None]] = None,
                 should_stop: Optional[Callable[[], bool]] = None) -> dict:
    costs = costs or CostModel()
    days = sorted(d for d in bundle.bars["date"].unique() if pd.Timestamp(start) <= d <= pd.Timestamp(end))
    windows = []
    i = 0
    while i + train_days + 1 <= len(days):
        tr = (days[i], days[i + train_days - 1])
        te_end_i = min(len(days) - 1, i + train_days + test_days - 1)
        te = (days[i + train_days], days[te_end_i])
        windows.append((tr, te))
        i += test_days
        if te_end_i == len(days) - 1:
            break
    if not windows:
        raise ValueError("Not enough days for one walk-forward window; shorten the windows or add data")
    all_trades, rows = [], []
    for w, (tr, te) in enumerate(windows):
        if should_stop and should_stop():
            break
        res = optimize(strategy, bundle, tr[0], tr[1], space, method=method, n_trials=n_trials, objective=objective,
                       min_trades=min_trades, train_fraction=1.0, costs=costs, capital=capital, top_n=1)
        best = res["top"][0]["params"] if res["top"] else strategy.param_values()
        r = backtest.run(strategy, bundle, params=best, costs=costs, start=te[0], end=te[1], capital=capital)
        all_trades.extend(r["trades"])
        rows.append({"window": w + 1, "train": [str(pd.Timestamp(tr[0]).date()), str(pd.Timestamp(tr[1]).date())],
                     "test": [str(pd.Timestamp(te[0]).date()), str(pd.Timestamp(te[1]).date())], "params": best,
                     "train_metrics": res["top"][0]["train"] if res["top"] else None, "test_metrics": r["metrics"]})
        if progress:
            progress(w + 1, len(windows))
    for k, t in enumerate(all_trades):
        t["n"] = k + 1
    return {"windows": rows, "metrics": metrics.compute(all_trades, capital), "trades": all_trades,
            "breakdowns": metrics.breakdowns(all_trades)}
