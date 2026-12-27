"""Performance statistics from a list of closed trades."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def compute(trades: list[dict], capital: float = 100000.0) -> dict:
    if not trades:
        return {"trades": 0, "net_pnl": 0.0, "gross_pnl": 0.0, "costs": 0.0, "win_rate": 0.0, "profit_factor": 0.0,
                "expectancy": 0.0, "max_drawdown": 0.0, "max_drawdown_pct": 0.0, "sharpe": 0.0, "calmar": 0.0,
                "avg_win": 0.0, "avg_loss": 0.0, "max_consec_losses": 0, "best_trade": 0.0, "worst_trade": 0.0,
                "avg_hold_minutes": 0.0, "days_traded": 0, "capital": capital, "return_pct": 0.0}
    df = pd.DataFrame(trades)
    net = df["net_pnl"].to_numpy(float)
    wins = net[net > 0]
    losses = net[net <= 0]
    equity = capital + np.cumsum(net)
    peak = np.maximum.accumulate(np.r_[capital, equity])[1:]
    dd = equity - peak
    max_dd = float(dd.min()) if len(dd) else 0.0
    max_dd_pct = float((dd / peak).min() * 100) if len(dd) else 0.0
    daily = df.groupby(pd.to_datetime(df["exit_time"]).dt.date)["net_pnl"].sum()
    sharpe = 0.0
    if len(daily) > 1 and daily.std() > 0:
        sharpe = float(daily.mean() / daily.std() * math.sqrt(250))
    total = float(net.sum())
    days = max(1, (pd.to_datetime(df["exit_time"]).max() - pd.to_datetime(df["entry_time"]).min()).days)
    annual = total / capital * 365.0 / days
    calmar = float(annual / abs(max_dd_pct / 100)) if max_dd_pct < 0 else 0.0
    streak = best = 0
    for x in net:
        streak = streak + 1 if x <= 0 else 0
        best = max(best, streak)
    gross_win = float(wins.sum())
    gross_loss = float(-losses.sum())
    return {
        "trades": int(len(df)),
        "net_pnl": round(total, 2),
        "gross_pnl": round(float(df["gross_pnl"].sum()), 2),
        "costs": round(float(df["costs"].sum()), 2),
        "win_rate": round(float(len(wins) / len(df) * 100), 2),
        "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else (999.0 if gross_win > 0 else 0.0),
        "expectancy": round(total / len(df), 2),
        "max_drawdown": round(max_dd, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "sharpe": round(sharpe, 3),
        "calmar": round(calmar, 3),
        "avg_win": round(float(wins.mean()), 2) if len(wins) else 0.0,
        "avg_loss": round(float(losses.mean()), 2) if len(losses) else 0.0,
        "max_consec_losses": int(best),
        "best_trade": round(float(net.max()), 2),
        "worst_trade": round(float(net.min()), 2),
        "avg_hold_minutes": round(float(df["hold_minutes"].mean()), 1),
        "days_traded": int(len(daily)),
        "capital": capital,
        "return_pct": round(total / capital * 100, 2),
    }


def breakdowns(trades: list[dict]) -> dict:
    if not trades:
        return {"monthly": [], "weekday": [], "hour": [], "equity": []}
    df = pd.DataFrame(trades)
    et = pd.to_datetime(df["entry_time"])
    xt = pd.to_datetime(df["exit_time"])
    monthly = df.groupby(xt.dt.strftime("%Y-%m"))["net_pnl"].agg(["sum", "count"]).reset_index()
    weekday = df.groupby(et.dt.day_of_week)["net_pnl"].agg(["sum", "count", lambda s: (s > 0).mean() * 100]).reset_index()
    hour = df.groupby(et.dt.hour)["net_pnl"].agg(["sum", "count"]).reset_index()
    eq = np.cumsum(df["net_pnl"].to_numpy(float))
    return {
        "monthly": [{"month": r[0], "pnl": round(r[1], 2), "trades": int(r[2])} for r in monthly.itertuples(index=False)],
        "weekday": [{"weekday": int(r[0]), "pnl": round(r[1], 2), "trades": int(r[2]), "win_rate": round(r[3], 1)}
                    for r in weekday.itertuples(index=False)],
        "hour": [{"hour": int(r[0]), "pnl": round(r[1], 2), "trades": int(r[2])} for r in hour.itertuples(index=False)],
        "equity": [{"time": str(t), "equity": round(float(e), 2)} for t, e in zip(xt, eq)],
    }
