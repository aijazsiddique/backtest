"""Background jobs (backtests, optimizations, downloads), run by the worker process."""
from __future__ import annotations

import json
import time
import traceback
from typing import Optional

from . import db
from .brokers import accounts
from .data import demo, downloader
from .engine import backtest, metrics, optimize
from .engine.costs import CostModel
from .engine.spec import Strategy

KINDS = ("backtest", "optimize", "walkforward", "download", "download_recent", "demo_data")


def enqueue(kind: str, params: dict, title: str = "", strategy_id: Optional[int] = None) -> int:
    if kind not in KINDS:
        raise ValueError(f"unknown job kind {kind}")
    return db.ex("INSERT INTO jobs(kind,status,title,strategy_id,params,created) VALUES(?,?,?,?,?,?)",
                 (kind, "queued", title, strategy_id, json.dumps(params), time.time()))


def claim() -> Optional[dict]:
    with db.tx() as con:
        row = con.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
        if not row:
            return None
        con.execute("UPDATE jobs SET status='running', started=? WHERE id=?", (time.time(), row["id"]))
        return dict(row)


def _progress(job_id: int):
    last = [0.0]

    def cb(done, total, message: str = ""):
        now = time.time()
        if now - last[0] > 0.7 or done >= total:
            db.ex("UPDATE jobs SET progress=?, total=?, message=? WHERE id=?", (int(done), int(total), message[:300], job_id))
            last[0] = now
    return cb


def _stopper(job_id: int):
    last = [0.0, False]

    def stop() -> bool:
        if time.time() - last[0] > 1.0:
            r = db.q1("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,))
            last[1] = bool(r and r["cancel_requested"])
            last[0] = time.time()
        return last[1]
    return stop


def cost_model() -> CostModel:
    return CostModel.from_dict(db.kv_get("costs"))


def run_job(job: dict) -> dict:
    p = json.loads(job["params"])
    kind = job["kind"]
    prog = _progress(job["id"])
    stop = _stopper(job["id"])
    if kind in ("backtest", "optimize", "walkforward"):
        strat = Strategy(**p["strategy"])
        bundle = backtest.load_bundle(strat.underlying, p["start"], p["end"], strat.timeframe)
        capital = float(p.get("capital", 100000))
        if kind == "backtest":
            prog(0, 1, "Running backtest")
            r = backtest.run(strat, bundle, params=p.get("params"), costs=cost_model(), start=p["start"], end=p["end"],
                             capital=capital, collect_signals=True)
            r["breakdowns"] = metrics.breakdowns(r["trades"])
            prog(1, 1, "Done")
            return r
        if kind == "optimize":
            return optimize.optimize(strat, bundle, p["start"], p["end"], p["space"], method=p.get("method", "grid"),
                                     n_trials=int(p.get("n_trials", 100)), objective=p.get("objective", "net_pnl"),
                                     min_trades=int(p.get("min_trades", 10)),
                                     train_fraction=float(p.get("train_fraction", 0.7)), costs=cost_model(),
                                     capital=capital, progress=lambda d, t: prog(d, t, f"{d} of {t} runs"),
                                     should_stop=stop)
        return optimize.walk_forward(strat, bundle, p["start"], p["end"], p["space"],
                                     train_days=int(p.get("train_days", 60)), test_days=int(p.get("test_days", 20)),
                                     method=p.get("method", "optuna"), n_trials=int(p.get("n_trials", 40)),
                                     objective=p.get("objective", "net_pnl"), min_trades=int(p.get("min_trades", 5)),
                                     costs=cost_model(), capital=capital,
                                     progress=lambda d, t: prog(d, t, f"window {d} of {t}"), should_stop=stop)
    if kind == "demo_data":
        out = {}
        for und, days in (("NIFTY", int(p.get("days", 60))), ("SENSEX", int(p.get("days", 60)) // 2)):
            prog(0, 1, f"Making demo data for {und}")
            out[und] = demo.generate(und, start=p.get("start", "2026-06-01"), days=days)
        return out
    if kind in ("download", "download_recent"):
        acc = int(p.get("account_id") or accounts.data_account("upstox") or 0)
        if not acc:
            raise ValueError("Add and log in to an Upstox account first (Settings)")
        b = accounts.client(acc)
        if b.name != "upstox":
            raise ValueError("History downloads use an Upstox account")
        if kind == "download":
            return downloader.download_upstox(b, p["underlying"], p["start"], p["end"],
                                              strikes_each_side=int(p.get("strikes_each_side", 10)),
                                              with_options=bool(p.get("with_options", True)),
                                              with_futures=bool(p.get("with_futures", True)),
                                              days_before_expiry=int(p.get("days_before_expiry", 8)),
                                              progress=prog, should_stop=stop)
        return downloader.download_recent_upstox(b, p["underlying"], p["start"], p["end"],
                                                 strikes_each_side=int(p.get("strikes_each_side", 10)), progress=prog)
    raise ValueError(f"unknown job kind {kind}")


def execute(job: dict) -> None:
    try:
        result = run_job(job)
        cancelled = bool((db.q1("SELECT cancel_requested FROM jobs WHERE id=?", (job["id"],)) or {}).get("cancel_requested"))
        db.ex("UPDATE jobs SET status=?, result=?, finished=? WHERE id=?",
              ("cancelled" if cancelled else "done", json.dumps(result, default=str), time.time(), job["id"]))
    except Exception as e:
        db.ex("UPDATE jobs SET status='error', error=?, finished=? WHERE id=?",
              (f"{e}", time.time(), job["id"]))
        db.log(f"Job {job['id']} ({job['kind']}) failed: {e}\n{traceback.format_exc()[-1500:]}", "error", "worker")


def recover_stuck() -> None:
    """Jobs left 'running' by a crash or restart go back to the error state with a clear message."""
    db.ex("UPDATE jobs SET status='error', error='The worker restarted while this job was running', finished=? "
          "WHERE status='running'", (time.time(),))
