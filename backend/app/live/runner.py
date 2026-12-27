"""Runs a deployed strategy on live data, in paper, shadow, sandbox or live mode.

The same strategy code as the backtest decides entries (on closed bars). Exits (stop, target, trailing,
time, max hold) are checked on every step from live option prices; the opposite signal on bar close.

Modes:
  paper   - fills at the live price plus slippage; nothing is sent anywhere
  shadow  - like paper, and logs the exact order that live mode would send
  sandbox - sends the order to Upstox's sandbox (never real money), fills like paper
  live    - real orders, only when armed for today and every risk check passes
"""
from __future__ import annotations

import json
import math
import time
import traceback
from datetime import datetime
from typing import Optional

import numpy as np
import pandas as pd

from .. import db
from ..brokers import accounts
from ..brokers.base import Broker, OrderRequest
from ..data.instruments import get_underlying
from ..engine import bars as barlib
from ..engine.backtest import DataBundle, choose_expiry, choose_strike, compute_signals
from ..engine.costs import CostModel
from ..engine.spec import Strategy, resolve
from . import risk
from .market import BrokerMarketData, MarketData


def _hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def _tick(px: float, tick: float = 0.05) -> float:
    return round(round(px / tick) * tick, 2)


class Runner:
    def __init__(self, dep_id: int, market: Optional[MarketData] = None, order_broker: Optional[Broker] = None):
        self.dep_id = dep_id
        self._market = market
        self._order_broker = order_broker
        self._last_recon = 0.0

    # ---- helpers ---------------------------------------------------------------------------------
    def dep(self) -> dict:
        d = db.q1("SELECT * FROM deployments WHERE id=?", (self.dep_id,))
        if not d:
            raise ValueError("deployment gone")
        return d

    def log(self, msg: str, level: str = "info"):
        db.log(msg, level, "runner", self.dep_id)

    def state(self, d: dict) -> dict:
        return json.loads(d.get("state") or "{}")

    def save_state(self, st: dict):
        db.ex("UPDATE deployments SET state=?, heartbeat=?, updated=? WHERE id=?",
              (json.dumps(st, default=str), time.time(), time.time(), self.dep_id))

    def market(self, d: dict) -> MarketData:
        if self._market is None:
            acc = d.get("account_id") or accounts.data_account()
            if not acc:
                raise RuntimeError("No broker account for live data; add one in Settings")
            self._market = BrokerMarketData(accounts.client(int(acc)))
        return self._market

    def order_broker(self, d: dict) -> Broker:
        if self._order_broker is None:
            if not d.get("account_id"):
                raise RuntimeError("Choose a broker account for this deployment")
            self._order_broker = accounts.client(int(d["account_id"]), sandbox=(d["mode"] == "sandbox"))
        return self._order_broker

    def open_position(self) -> Optional[dict]:
        return db.q1("SELECT * FROM positions WHERE deployment_id=? AND status='open' ORDER BY id DESC LIMIT 1",
                     (self.dep_id,))

    # ---- one step (called every few seconds) ------------------------------------------------------
    def step(self) -> dict:
        d = self.dep()
        if d["status"] != "running":
            return {"skipped": "not running"}
        strat = Strategy(**json.loads(d["spec"]))
        params = strat.param_values(json.loads(d["params"] or "{}"))
        limits = risk.RiskLimits.from_dict(json.loads(d["risk"] or "{}"))
        md = self.market(d)
        now = md.now()
        st = self.state(d)
        mod = now.hour * 60 + now.minute
        if now.weekday() >= 5 or mod < 555 or mod >= 930:
            # outside market hours: disarm at day end so live needs a fresh arm each day
            if d["armed"] and d.get("armed_day") != now.strftime("%Y-%m-%d"):
                db.ex("UPDATE deployments SET armed=0 WHERE id=?", (self.dep_id,))
            self.save_state(st)
            return {"skipped": "market closed"}

        pos = self.open_position()
        if db.kv_get(f"close_request:{self.dep_id}", False):
            db.kv_set(f"close_request:{self.dep_id}", False)
            if pos:
                self.exit(d, strat, pos, md, "manual")
                pos = None
        if risk.kill_switch_on():
            if pos:
                self.exit(d, strat, pos, md, "kill_switch")
            db.ex("UPDATE deployments SET status='stopped', armed=0 WHERE id=?", (self.dep_id,))
            self.log("Stopped by the kill switch", "warning")
            return {"stopped": "kill switch"}

        if pos:
            self.manage(d, strat, params, pos, md, now)

        tf = strat.timeframe
        last_done = pd.Timestamp(st.get("last_bar_close")) if st.get("last_bar_close") else None
        idx, fut = md.history(strat.underlying, days=12)
        if idx.empty:
            self.save_state(st)
            return {"skipped": "no data"}
        m1, bars = barlib.build(idx, fut, tf)
        if bars.empty:
            self.save_state(st)
            return {"skipped": "no bars"}
        # the last bar counts only when all its minutes are in
        latest = bars.iloc[-1]
        expected_end = latest["ts"] + pd.Timedelta(minutes=tf)
        if pd.Timestamp(latest["close_ts"]) < min(expected_end, latest["date"] + pd.Timedelta(minutes=930)):
            bars = bars.iloc[:-1]
        if bars.empty:
            self.save_state(st)
            return {"skipped": "bar forming"}
        bar_close = pd.Timestamp(bars["close_ts"].iloc[-1])
        if last_done is not None and bar_close <= last_done:
            self.save_state(st)
            return {"waiting": str(bar_close)}
        st["last_bar_close"] = str(bar_close)
        if (pd.Timestamp(now) - bar_close).total_seconds() > 300:
            st["note"] = "data is stale"
            self.save_state(st)
            self.log(f"Latest bar ({bar_close}) is more than 5 minutes old; no new entries", "warning")
            return {"skipped": "stale data"}
        contracts = md.contracts(strat.underlying)
        exps = sorted(pd.to_datetime(contracts["expiry"]).unique()) if len(contracts) else []
        bundle = DataBundle(underlying=strat.underlying, m1=m1, bars=bars.reset_index(drop=True), contracts=contracts,
                            expiries=exps, timeframe=tf)
        long_sig, short_sig, _ = compute_signals(strat, bundle, params)
        lg, sh = bool(long_sig[-1]), bool(short_sig[-1])
        st["last_signal"] = {"time": str(bar_close), "long": lg, "short": sh, "close": float(bars["close"].iloc[-1])}
        self.save_state(st)
        pos = self.open_position()
        if pos and strat.exits.exit_on_opposite and ((pos["direction"] == "long" and sh) or (pos["direction"] == "short" and lg)):
            self.exit(d, strat, pos, md, "opposite_signal")
            pos = None
        if not pos and (lg ^ sh):
            self.try_enter(d, strat, params, limits, md, bundle, "long" if lg else "short", bar_close)
        return {"bar": str(bar_close), "long": lg, "short": sh}

    # ---- entries ---------------------------------------------------------------------------------
    def try_enter(self, d, strat: Strategy, params, limits, md: MarketData, bundle: DataBundle, direction: str, t_sig):
        fl, leg, ex = strat.filters, strat.leg, strat.exits
        mod = t_sig.hour * 60 + t_sig.minute
        if mod < _hm(fl.entry_start) or mod > _hm(fl.entry_end) or mod >= _hm(ex.exit_time):
            return
        if t_sig.weekday() not in set(fl.weekdays):
            return
        day = t_sig.strftime("%Y-%m-%d")
        n_today = db.q1("SELECT COUNT(*) n FROM positions WHERE deployment_id=? AND substr(entry_time,1,10)=?",
                        (self.dep_id, day))["n"]
        if n_today >= int(resolve(fl.max_trades_per_day, params)):
            return
        losses = db.q1("SELECT COUNT(*) n FROM positions WHERE deployment_id=? AND status='closed' AND net_pnl<=0 "
                       "AND substr(entry_time,1,10)=?", (self.dep_id, day))["n"]
        if int(resolve(fl.max_losses_per_day, params)) and losses >= int(resolve(fl.max_losses_per_day, params)):
            return
        u = get_underlying(strat.underlying)
        opt_type = ("CE" if direction == "long" else "PE") if leg.side == "buy" else ("PE" if direction == "long" else "CE")
        expiry = choose_expiry(bundle, t_sig.normalize(), leg.expiry, leg.expiry_day)
        if expiry is None:
            self.log("No expiry to trade today (expiry-day rule)")
            return
        spot = float(bundle.bars["close"].iloc[-1])
        pick = choose_strike(bundle, expiry, opt_type, spot, int(resolve(leg.strike_offset, params)), u.strike_step)
        if pick is None:
            self.log(f"No {opt_type} contract near {spot:.0f} for {expiry.date()}", "warning")
            return
        strike, c = pick
        lots = int(resolve(leg.lots, params))
        try:
            risk.check_order(d, limits, lots, is_exit=False, open_positions=0)
        except risk.RiskBlocked as e:
            self.log(f"Entry blocked: {e}", "warning")
            return
        key = c["instrument_key"]
        ltp = md.ltp([key]).get(key)
        if not ltp:
            self.log(f"No live price for {c['trading_symbol']}; entry skipped", "warning")
            return
        side = "BUY" if leg.side == "buy" else "SELL"
        qty = lots * int(c["lot_size"])
        fill = self.execute(d, strat, limits, c, side, qty, ltp, is_exit=False)
        if fill is None:
            return
        sgn = 1 if leg.side == "buy" else -1
        sl_v, tgt_v = resolve(ex.sl_value, params), resolve(ex.tgt_value, params)
        stop = fill * (1 - sgn * sl_v / 100) if ex.sl_type == "pct" else fill - sgn * sl_v if ex.sl_type == "points" else None
        target = fill * (1 + sgn * tgt_v / 100) if ex.tgt_type == "pct" else fill + sgn * tgt_v if ex.tgt_type == "points" else None
        meta = {"spot_at_entry": spot, "signal_time": str(t_sig), "tick_size": c.get("tick_size") or 0.05}
        db.ex("INSERT INTO positions(deployment_id,mode,symbol,instrument_key,direction,side,opt_type,strike,expiry,lots,"
              "lot_size,qty,entry_time,entry_price,stop,target,best,status,meta) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (self.dep_id, d["mode"], c["trading_symbol"], key, direction, leg.side, opt_type, strike,
               str(pd.Timestamp(expiry).date()), lots, int(c["lot_size"]), qty, str(md.now())[:19], fill, stop, target,
               fill, "open", json.dumps(meta)))
        self.log(f"Entered {side} {qty} {c['trading_symbol']} at {fill:.2f} ({d['mode']})")

    # ---- exits -----------------------------------------------------------------------------------
    def manage(self, d, strat: Strategy, params, pos: dict, md: MarketData, now: datetime):
        ex = strat.exits
        mod = now.hour * 60 + now.minute
        if mod >= _hm(ex.exit_time):
            return self.exit(d, strat, pos, md, "time")
        mh = resolve(ex.max_hold_minutes, params)
        if mh and (pd.Timestamp(now) - pd.Timestamp(pos["entry_time"])).total_seconds() >= mh * 60:
            return self.exit(d, strat, pos, md, "max_hold")
        ltp = md.ltp([pos["instrument_key"]]).get(pos["instrument_key"])
        if not ltp:
            return
        sgn = 1 if pos["side"] == "buy" else -1
        best = pos["best"] or pos["entry_price"]
        stop = pos["stop"]
        if ex.trail_type != "none":
            tr_v, act = resolve(ex.trail_value, params), resolve(ex.trail_activate, params)
            gain = (best - pos["entry_price"]) * sgn
            need = act if ex.trail_type == "points" else pos["entry_price"] * act / 100
            if gain >= need:
                dist = tr_v if ex.trail_type == "points" else best * tr_v / 100
                trail = best - sgn * dist
                if stop is None or (trail - stop) * sgn > 0:
                    stop = trail
        if stop is not None and (ltp - stop) * sgn <= 0:
            return self.exit(d, strat, pos, md, "stop", ltp)
        if pos["target"] is not None and (ltp - pos["target"]) * sgn >= 0:
            return self.exit(d, strat, pos, md, "target", ltp)
        best = max(best, ltp) if sgn > 0 else min(best, ltp)
        db.ex("UPDATE positions SET best=?, stop=? WHERE id=?", (best, stop, pos["id"]))

    def exit(self, d, strat: Strategy, pos: dict, md: MarketData, reason: str, ltp: Optional[float] = None):
        limits = risk.RiskLimits.from_dict(json.loads(d["risk"] or "{}"))
        if ltp is None:
            ltp = md.ltp([pos["instrument_key"]]).get(pos["instrument_key"]) or pos["best"] or pos["entry_price"]
        side = "SELL" if pos["side"] == "buy" else "BUY"
        c = {"instrument_key": pos["instrument_key"], "trading_symbol": pos["symbol"],
             "tick_size": json.loads(pos["meta"] or "{}").get("tick_size", 0.05)}
        fill = self.execute(d, strat, limits, c, side, int(pos["qty"]), ltp, is_exit=True, position_id=pos["id"])
        if fill is None:
            self.log(f"Exit of {pos['symbol']} did not fill; will retry", "error")
            return
        u = get_underlying(strat.underlying)
        sgn = 1 if pos["side"] == "buy" else -1
        gross = (fill - pos["entry_price"]) * pos["qty"] * sgn
        cm = CostModel.from_dict(db.kv_get("costs"))
        day = pd.Timestamp(md.now())
        costs = cm.order_cost(day, u.exchange, pos["side"], pos["entry_price"], pos["qty"]) + \
            cm.order_cost(day, u.exchange, "sell" if pos["side"] == "buy" else "buy", fill, pos["qty"])
        db.ex("UPDATE positions SET exit_time=?, exit_price=?, gross_pnl=?, costs=?, net_pnl=?, exit_reason=?, "
              "status='closed' WHERE id=?", (str(md.now())[:19], fill, gross, costs, gross - costs, reason, pos["id"]))
        self.log(f"Exited {pos['symbol']} at {fill:.2f} ({reason}); P&L {gross - costs:.0f}")
        if risk.day_pnl(self.dep_id) <= -abs(limits.daily_loss_limit) and limits.daily_loss_limit > 0:
            db.ex("UPDATE deployments SET armed=0 WHERE id=?", (self.dep_id,))
            db.ex("UPDATE deployments SET status='stopped' WHERE id=?", (self.dep_id,))
            self.log("Daily loss limit reached: strategy stopped and disarmed for today", "warning")

    # ---- orders ----------------------------------------------------------------------------------
    def execute(self, d, strat: Strategy, limits: risk.RiskLimits, c: dict, side: str, qty: int, ltp: float,
                is_exit: bool, position_id: Optional[int] = None) -> Optional[float]:
        mode = d["mode"]
        slip = strat.execution.slippage_pct / 100.0
        paper_fill = ltp * (1 + slip) if side == "BUY" else max(0.05, ltp * (1 - slip))
        tick = float(c.get("tick_size") or 0.05)
        limit_px = _tick(ltp * (1 + limits.limit_buffer_pct / 100) if side == "BUY" else
                         max(tick, ltp * (1 - limits.limit_buffer_pct / 100)), tick)
        u = get_underlying(strat.underlying)
        req = OrderRequest(instrument_key=c["instrument_key"], symbol=c["trading_symbol"], side=side, qty=qty,
                           price=limit_px, order_type="LIMIT", product=limits.product, tag=f"bt{self.dep_id}",
                           exchange=u.angel_fo_exchange)
        base = (self.dep_id, position_id, time.time(), mode, None, c["trading_symbol"], c["instrument_key"], side, qty,
                "LIMIT", limit_px)
        if mode in ("paper", "shadow"):
            status = "shadow" if mode == "shadow" else "paper_filled"
            db.ex("INSERT INTO orders(deployment_id,position_id,ts,mode,broker,symbol,instrument_key,side,qty,order_type,"
                  "price,status,avg_price,filled_qty,request) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  base + (status, paper_fill, qty, json.dumps(req.__dict__)))
            return paper_fill
        broker = self.order_broker(d)
        if mode == "live":
            try:
                if not is_exit:
                    risk.check_live_allowed(d, limits)
            except risk.RiskBlocked as e:
                self.log(f"Live order blocked: {e}", "warning")
                return None
        res = broker.place_order(req)
        oid = res.order_ids[0] if res.order_ids else None
        row_id = db.ex("INSERT INTO orders(deployment_id,position_id,ts,mode,broker,symbol,instrument_key,side,qty,"
                       "order_type,price,status,broker_order_id,request,response,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       base[:4] + (broker.name,) + base[5:] + ("sent" if res.ok else "rejected", oid,
                                                               json.dumps(req.__dict__), json.dumps(res.raw, default=str),
                                                               res.error))
        if not res.ok:
            self.log(f"Order rejected: {res.error}", "error")
            return None
        if mode == "sandbox":
            db.ex("UPDATE orders SET status='sandbox_ok', avg_price=?, filled_qty=? WHERE id=?", (paper_fill, qty, row_id))
            return paper_fill
        # live: wait for the fill, cancel what is left after ~20 seconds
        filled, avg = 0, 0.0
        deadline = time.time() + 20
        while time.time() < deadline:
            s = broker.order_status(oid)
            filled, avg = s.filled_qty, s.avg_price
            if s.status in ("complete", "rejected", "cancelled"):
                break
            time.sleep(1.0)
        else:
            broker.cancel_order(oid)
            s = broker.order_status(oid)
            filled, avg = s.filled_qty, s.avg_price
        db.ex("UPDATE orders SET status=?, avg_price=?, filled_qty=? WHERE id=?", (s.status, avg, filled, row_id))
        if filled <= 0:
            self.log(f"Live order {oid} not filled ({s.status} {s.message})", "error")
            return None
        if filled < qty:
            self.log(f"Live order {oid} filled {filled} of {qty}; check the broker", "error")
            if position_id:
                db.ex("UPDATE positions SET qty=? WHERE id=?", (qty - filled, position_id))
        return float(avg or limit_px)

    def reconcile(self, d) -> Optional[str]:
        """Live only: compare our open position with the broker's net quantity."""
        if d["mode"] != "live" or time.time() - self._last_recon < 60:
            return None
        self._last_recon = time.time()
        pos = self.open_position()
        try:
            bpos = {p["instrument_key"]: p["qty"] for p in self.order_broker(d).positions()}
        except Exception as e:
            return f"could not read broker positions: {e}"
        want = 0
        if pos:
            want = pos["qty"] if pos["side"] == "buy" else -pos["qty"]
            have = bpos.get(pos["instrument_key"], 0)
            if have != want:
                msg = f"Position mismatch on {pos['symbol']}: app {want}, broker {have}"
                self.log(msg, "error")
                return msg
        return None


_runners: dict[int, Runner] = {}


def tick_all() -> None:
    """Called by the worker every few seconds."""
    # positions of stopped strategies still need the kill switch and manual close to work
    for p in db.q("SELECT p.id, p.deployment_id FROM positions p JOIN deployments d ON d.id=p.deployment_id "
                  "WHERE p.status='open' AND d.status!='running'"):
        want = risk.kill_switch_on() or db.kv_get(f"close_request:{p['deployment_id']}", False)
        if want:
            db.kv_set(f"close_request:{p['deployment_id']}", False)
            r = _runners.get(p["deployment_id"]) or Runner(p["deployment_id"])
            d = r.dep()
            pos = db.q1("SELECT * FROM positions WHERE id=?", (p["id"],))
            try:
                r.exit(d, Strategy(**json.loads(d["spec"])), pos, r.market(d),
                       "kill_switch" if risk.kill_switch_on() else "manual")
            except Exception as e:
                db.log(f"Could not close {pos['symbol']}: {e}", "error", "risk", d["id"])
    for d in db.q("SELECT id FROM deployments WHERE status='running'"):
        r = _runners.setdefault(d["id"], Runner(d["id"]))
        try:
            r.step()
            r.reconcile(r.dep())
        except Exception as e:
            db.log(f"Runner error: {e}\n{traceback.format_exc()[-1200:]}", "error", "runner", d["id"])
            db.ex("UPDATE deployments SET heartbeat=? WHERE id=?", (time.time(), d["id"]))
    for dep_id in list(_runners):
        if not db.q1("SELECT 1 FROM deployments WHERE id=? AND status='running'", (dep_id,)):
            _runners.pop(dep_id, None)


def flatten_all(reason: str = "kill switch") -> int:
    """Close every open position now (used by the kill switch from the web app)."""
    n = 0
    for p in db.q("SELECT * FROM positions WHERE status='open'"):
        d = db.q1("SELECT * FROM deployments WHERE id=?", (p["deployment_id"],))
        if not d:
            continue
        r = _runners.get(d["id"]) or Runner(d["id"])
        try:
            r.exit(d, Strategy(**json.loads(d["spec"])), p, r.market(d), reason)
            n += 1
        except Exception as e:
            db.log(f"Flatten failed for {p['symbol']}: {e}", "error", "risk", d["id"])
    return n
