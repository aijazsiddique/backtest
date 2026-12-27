"""Engine tests: no look-ahead, hand-checked trades, costs, optimizer."""
import numpy as np
import pandas as pd
import pytest

from app.engine import backtest, bars as barlib, optimize
from app.engine.costs import CostModel
from app.engine.features import orderflow, profile, smc
from app.engine.features.registry import FeatureContext, evaluate
from app.engine.spec import Strategy, example_strategy


def _bundle(start="2026-06-08", end="2026-07-03", tf=5):
    return backtest.load_bundle("NIFTY", start, end, tf)


def test_bars_anchor_and_close_time(demo_data):
    b = _bundle(tf=15)
    first = b.bars[b.bars["date"] == b.bars["date"].iloc[-1]].iloc[0]
    assert first["ts"].strftime("%H:%M") == "09:15"
    assert first["close_ts"].strftime("%H:%M") == "09:30"


@pytest.mark.parametrize("kind", ["smc", "vp", "mp", "of", "price", "talib"])
def test_no_lookahead(demo_data, kind):
    """A feature value at bar i must not change when later bars are added."""
    b = _bundle(tf=5)
    cut = len(b.bars) - 60
    m1_cut = b.m1.iloc[: int(b.bars["i1_end"].iloc[cut - 1]) + 1]
    bars_cut = b.bars.iloc[:cut]
    full = FeatureContext(b.m1, b.bars, b.expiries, {}, 50)
    part = FeatureContext(m1_cut, bars_cut, b.expiries, {}, 50)
    from app.engine.spec import Operand
    names = {"smc": smc.OUTPUTS, "vp": profile.VP_OUTPUTS, "mp": profile.MP_OUTPUTS, "of": orderflow.OUTPUTS,
             "price": ["close", "vwap", "or_high", "day_high"], "talib": ["EMA"]}[kind]
    for name in names:
        if kind == "talib":
            op = Operand(kind="talib", name="EMA", output="real", params={"timeperiod": 9})
        else:
            op = Operand(kind=kind, name=name)
        a = full.series(op).iloc[:cut].to_numpy(float)
        c = part.series(op).to_numpy(float)
        np.testing.assert_allclose(a, c, equal_nan=True, err_msg=f"{kind}.{name} looks ahead")


def test_swing_needs_confirmation():
    h = np.array([1, 2, 3, 10, 3, 2, 1, 1, 1], float)
    df = pd.DataFrame({"open": h, "high": h, "low": h - 0.5, "close": h})
    out = smc.compute(df, swing_length=2)
    sh = out["swing_high"].to_numpy()
    assert np.isnan(sh[4])  # bar 3 is a swing high, but only known 2 bars later
    assert sh[5] == 10


def test_value_area_contains_poc():
    hist = np.array([1, 2, 5, 9, 4, 1, 0, 1], float)
    poc, val, vah = profile._value_area(hist, 0.7)
    assert poc == 3 and val <= poc <= vah
    assert hist[val:vah + 1].sum() >= 0.7 * hist.sum()


def test_costs_stt_dates():
    cm = CostModel()
    old = cm.order_cost("2026-03-31", "NSE", "sell", 100, 75)
    new = cm.order_cost("2026-04-01", "NSE", "sell", 100, 75)
    assert round(new - old, 4) == round(100 * 75 * 0.0005, 4)  # 0.10% -> 0.15%
    assert cm.order_cost("2026-04-01", "NSE", "buy", 100, 75) < new  # no STT on the buy side


def test_backtest_hand_checked(demo_data):
    """Force one entry and check entry/exit against the raw option candles."""
    b = _bundle(tf=5)
    s = Strategy(**{**example_strategy(), "params": [], "long": None, "short": None,
                    "exits": {"sl_type": "none", "tgt_type": "none", "exit_time": "15:15", "exit_on_opposite": False},
                    "execution": {"slippage_pct": 0, "slippage_points": 0},
                    "filters": {"entry_start": "09:15", "entry_end": "15:00", "max_trades_per_day": 1}})
    long_sig = np.zeros(len(b.bars), bool)
    day = b.bars["date"].unique()[5]
    i = int(np.flatnonzero((b.bars["date"] == day) & (b.bars["close_ts"].dt.strftime("%H:%M") == "10:00"))[0])
    long_sig[i] = True
    r = backtest.run(s, b, costs=CostModel(brokerage_per_order=0, stt_schedule=[["2000-01-01", 0]],
                                           nse_txn_schedule=[["2000-01-01", 0]], sebi_rate=0, stamp_rate=0),
                     start=day, end=day, signals=(long_sig, np.zeros(len(b.bars), bool)))
    assert len(r["trades"]) == 1
    t = r["trades"][0]
    assert t["entry_time"].endswith("10:00:00")  # first candle at/after the 10:00 close
    opt = b.option(t["expiry"], t["strike"], "CE")
    e = opt[opt["ts"] == pd.Timestamp(t["entry_time"])].iloc[0]
    x = opt[opt["ts"] == pd.Timestamp(t["exit_time"])].iloc[0]
    assert t["entry_price"] == round(e["open"], 2)
    assert t["exit_time"].endswith("15:15:00") and t["exit_price"] == round(x["open"], 2)
    assert t["net_pnl"] == round((x["open"] - e["open"]) * t["qty"], 2)
    spot = float(b.bars["close"].iloc[i])
    assert t["strike"] == round(spot / 50) * 50


def test_stop_first_when_both_hit(demo_data):
    b = _bundle(tf=5)
    s = Strategy(**{**example_strategy(), "params": [], "long": None, "short": None,
                    "exits": {"sl_type": "pct", "sl_value": 0.01, "tgt_type": "pct", "tgt_value": 0.01,
                              "exit_time": "15:15", "exit_on_opposite": False},
                    "execution": {"slippage_pct": 0}, "filters": {"entry_start": "09:15", "entry_end": "15:00"}})
    sig = np.zeros(len(b.bars), bool)
    sig[50] = True
    r = backtest.run(s, b, signals=(sig, np.zeros(len(b.bars), bool)))
    assert r["trades"][0]["exit_reason"] in ("stop", "stop_or_trail")


def test_example_strategy_and_optimizer(demo_data):
    b = _bundle(tf=5)
    s = Strategy(**example_strategy())
    r = backtest.run(s, b)
    assert r["metrics"]["trades"] > 0
    res = optimize.optimize(s, b, "2026-06-08", "2026-07-03", {"fast": {"min": 5, "max": 9, "step": 2}}, "grid",
                            min_trades=1)
    assert res["evaluated"] == 3 and "test" in res["top"][0]
    wf = optimize.walk_forward(s, b, "2026-06-08", "2026-07-03", {"fast": {"min": 5, "max": 9, "step": 2}},
                               train_days=8, test_days=4, method="grid", min_trades=1)
    assert len(wf["windows"]) >= 2
