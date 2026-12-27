"""Paper and live runner tests on replayed data with a mock broker. Nothing here reaches a real broker."""
import json
import time
from datetime import datetime, timedelta

import pandas as pd
import pytest

from app import db
from app.brokers.mock import MockBroker
from app.engine.spec import Strategy, example_strategy
from app.live import risk, runner
from app.live.market import ReplayMarketData


def _make_dep(mode="paper", risk_over=None, account_id=None):
    spec = Strategy(**{**example_strategy(), "filters": {"entry_start": "09:30", "entry_end": "15:00",
                                                         "max_trades_per_day": 5}})
    lim = risk.RiskLimits(**{"daily_loss_limit": 100000, "max_orders_per_day": 50, "trade_start": "09:15",
                             "trade_end": "15:20", **(risk_over or {})})
    return db.ex("INSERT INTO deployments(name,strategy_id,spec,params,mode,account_id,status,armed,risk,created,updated) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?,?)", ("test dep", 1, spec.model_dump_json(), "{}", mode, account_id,
                                                   "running", 0, json.dumps(lim.to_dict()), time.time(), time.time()))


def _replay_day(dep_id, day, monkeypatch, broker=None, until="15:29"):
    md = ReplayMarketData("NIFTY", datetime.combine(pd.Timestamp(day).date(), datetime.min.time()))
    monkeypatch.setattr(risk, "ist_now", lambda: md.clock)
    monkeypatch.setattr(risk, "today_str", lambda: md.clock.strftime("%Y-%m-%d"))
    r = runner.Runner(dep_id, market=md, order_broker=broker)
    t = md.clock.replace(hour=9, minute=16)
    end = md.clock.replace(hour=int(until[:2]), minute=int(until[3:]))
    while t <= end:
        md.clock = t + timedelta(seconds=5)
        r.step()
        t += timedelta(minutes=1)
    return r


def _days():
    """Demo days, the busiest (most backtest trades) first, skipping the first week of warm-up."""
    from app.data import store
    from app.engine import backtest
    idx = store.read_series("NIFTY", "index")
    days = sorted(idx["ts"].dt.normalize().unique())[6:]
    s = Strategy(**{**example_strategy(), "filters": {"entry_start": "09:30", "entry_end": "15:00",
                                                       "max_trades_per_day": 5}})
    b = backtest.load_bundle("NIFTY", days[0], days[-1], 5)
    r = backtest.run(s, b, start=days[0], end=days[-1])
    count = {}
    for t in r["trades"]:
        d = pd.Timestamp(t["entry_time"]).normalize()
        count[d] = count.get(d, 0) + 1
    ranked = sorted(count, key=lambda d: -count[d])
    return ranked * 20  # tests index [12]; any busy day works


def test_paper_runner_trades_like_backtest(demo_data, fresh_db, monkeypatch):
    dep = _make_dep("paper")
    day = _days()[0]
    _replay_day(dep, day, monkeypatch)
    pos = db.q("SELECT * FROM positions WHERE deployment_id=?", (dep,))
    assert pos, "paper runner should take trades on a demo day"
    assert all(p["status"] == "closed" for p in pos), "everything is closed by the exit time"
    orders = db.q("SELECT * FROM orders WHERE deployment_id=?", (dep,))
    assert orders and all(o["mode"] == "paper" for o in orders)
    # paper entries happen at signal bars that the backtest also sees
    from app.engine import backtest
    b = backtest.load_bundle("NIFTY", day, day, 5)
    s = Strategy(**json.loads(db.q1("SELECT spec FROM deployments WHERE id=?", (dep,))["spec"]))
    bt = backtest.run(s, b, start=day, end=day)
    bt_signals = {t["signal_time"][11:16] for t in bt["trades"]}
    live_signals = {json.loads(p["meta"])["signal_time"][11:16] for p in pos}
    assert live_signals & bt_signals


def test_live_needs_arming(demo_data, fresh_db, monkeypatch):
    broker = MockBroker()
    acc = db.ex("INSERT INTO broker_accounts(broker,label,creds_enc,status,created) VALUES('upstox','t','x','connected',?)",
                (time.time(),))
    dep = _make_dep("live", account_id=acc)
    _replay_day(dep, _days()[0], monkeypatch, broker=broker, until="11:30")
    assert not broker.orders, "no live order may go out while not armed"
    assert db.q1("SELECT COUNT(*) n FROM positions WHERE deployment_id=?", (dep,))["n"] == 0


def test_live_armed_sends_limit_orders_and_respects_lot_cap(demo_data, fresh_db, monkeypatch):
    broker = MockBroker()
    acc = db.ex("INSERT INTO broker_accounts(broker,label,creds_enc,status,created) VALUES('upstox','t','x','connected',?)",
                (time.time(),))
    day = _days()[0]
    dep = _make_dep("live", account_id=acc)
    db.ex("UPDATE deployments SET armed=1, armed_day=? WHERE id=?", (pd.Timestamp(day).strftime("%Y-%m-%d"), dep))
    monkeypatch.setattr(runner.time, "sleep", lambda s: None)
    _replay_day(dep, day, monkeypatch, broker=broker)
    assert broker.orders, "armed live deployment should send orders to the (mock) broker"
    for o in broker.orders.values():
        assert o["req"].order_type == "LIMIT" and o["req"].qty % 75 == 0 and o["req"].qty <= 75
    # lot cap: 2 lots asked, 1 allowed -> entry blocked
    db.ex("DELETE FROM positions")
    dep2 = _make_dep("live", risk_over={"max_lots_per_order": 1}, account_id=acc)
    spec = json.loads(db.q1("SELECT spec FROM deployments WHERE id=?", (dep2,))["spec"])
    spec["leg"]["lots"] = 2
    db.ex("UPDATE deployments SET spec=?, armed=1, armed_day=? WHERE id=?",
          (json.dumps(spec), pd.Timestamp(day).strftime("%Y-%m-%d"), dep2))
    n_before = len(broker.orders)
    _replay_day(dep2, day, monkeypatch, broker=broker, until="12:00")
    assert len(broker.orders) == n_before


def test_rejected_order_creates_no_position(demo_data, fresh_db, monkeypatch):
    broker = MockBroker(reject=True)
    acc = db.ex("INSERT INTO broker_accounts(broker,label,creds_enc,status,created) VALUES('upstox','t','x','connected',?)",
                (time.time(),))
    day = _days()[0]
    dep = _make_dep("live", account_id=acc)
    db.ex("UPDATE deployments SET armed=1, armed_day=? WHERE id=?", (pd.Timestamp(day).strftime("%Y-%m-%d"), dep))
    _replay_day(dep, day, monkeypatch, broker=broker, until="12:00")
    assert db.q1("SELECT COUNT(*) n FROM positions WHERE deployment_id=?", (dep,))["n"] == 0
    assert db.q1("SELECT COUNT(*) n FROM orders WHERE deployment_id=? AND status='rejected'", (dep,))["n"] >= 1


def test_kill_switch_closes_and_stops(demo_data, fresh_db, monkeypatch):
    dep = _make_dep("paper")
    day = _days()[0]
    md = ReplayMarketData("NIFTY", datetime.combine(pd.Timestamp(day).date(), datetime.min.time()))
    monkeypatch.setattr(risk, "ist_now", lambda: md.clock)
    r = runner.Runner(dep, market=md)
    t = md.clock.replace(hour=9, minute=16)
    opened = False
    while t <= md.clock.replace(hour=15, minute=0):
        md.clock = t + timedelta(seconds=5)
        r.step()
        if db.q1("SELECT 1 FROM positions WHERE deployment_id=? AND status='open'", (dep,)):
            opened = True
            break
        t += timedelta(minutes=1)
    assert opened
    risk.set_kill_switch(True)
    md.clock += timedelta(minutes=1)
    r.step()
    assert not db.q1("SELECT 1 FROM positions WHERE deployment_id=? AND status='open'", (dep,))
    assert db.q1("SELECT status FROM deployments WHERE id=?", (dep,))["status"] == "stopped"
    risk.set_kill_switch(False)


def test_daily_loss_limit_blocks_entries(fresh_db, monkeypatch):
    dep = _make_dep("paper", risk_over={"daily_loss_limit": 1000})
    today = risk.today_str()
    db.ex("INSERT INTO positions(deployment_id,mode,status,net_pnl,exit_time) VALUES(?,?,?,?,?)",
          (dep, "paper", "closed", -1500, today + " 10:00:00"))
    d = db.q1("SELECT * FROM deployments WHERE id=?", (dep,))
    monkeypatch.setattr(risk, "ist_now", lambda: datetime.strptime(today + " 11:00", "%Y-%m-%d %H:%M"))
    with pytest.raises(risk.RiskBlocked):
        risk.check_order(d, risk.RiskLimits(daily_loss_limit=1000, trade_start="09:15", trade_end="15:20"), 1,
                         is_exit=False, open_positions=0)
    # exits are never blocked
    risk.check_order(d, risk.RiskLimits(daily_loss_limit=1000), 1, is_exit=True, open_positions=1)
