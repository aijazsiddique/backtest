"""API tests: login, CSRF guard, strategies, a backtest job, deployments and the kill switch."""
import pytest
from fastapi.testclient import TestClient

from app import db, jobs
from app.engine.spec import example_strategy
from app.main import app

H = {"x-requested-with": "bt"}


@pytest.fixture()
def client(demo_data, fresh_db):
    with TestClient(app) as c:
        yield c


def _login(c):
    r = c.post("/api/auth/setup", json={"setup_code": "test-setup-code", "username": "aijaz",
                                        "password": "a-long-password-1"}, headers=H)
    assert r.status_code == 200, r.text
    return c


def test_setup_and_login(client):
    assert client.get("/api/auth/state").json()["setup_needed"] is True
    assert client.get("/api/strategies").status_code == 401
    bad = client.post("/api/auth/setup", json={"setup_code": "nope", "username": "x", "password": "a-long-password-1"},
                      headers=H)
    assert bad.status_code == 403
    _login(client)
    assert client.get("/api/strategies").status_code == 200
    client.post("/api/auth/logout", headers=H)
    assert client.get("/api/strategies").status_code == 401
    assert client.post("/api/auth/login", json={"username": "aijaz", "password": "wrong-password"},
                       headers=H).status_code == 401
    assert client.post("/api/auth/login", json={"username": "aijaz", "password": "a-long-password-1"},
                       headers=H).json()["ok"] is True
    # a second setup is refused
    assert client.post("/api/auth/setup", json={"setup_code": "test-setup-code", "username": "y",
                                                "password": "a-long-password-1"}, headers=H).status_code == 400


def test_csrf_header_required(client):
    _login(client)
    r = client.post("/api/strategies", json={"name": "x", "spec": example_strategy()})
    assert r.status_code == 403


def test_strategy_backtest_flow(client):
    _login(client)
    sid = client.post("/api/strategies", json={"name": "EMA test", "spec": example_strategy()}, headers=H).json()["id"]
    bad = client.post("/api/strategies", json={"name": "bad", "spec": {**example_strategy(), "timeframe": 7}}, headers=H)
    assert bad.status_code == 400
    jid = client.post("/api/runs/backtest", json={"strategy_id": sid, "start": "2026-06-08", "end": "2026-07-03"},
                      headers=H).json()["job_id"]
    job = jobs.claim()
    assert job["id"] == jid
    jobs.execute(job)
    res = client.get(f"/api/jobs/{jid}").json()
    assert res["status"] == "done", res.get("error")
    assert res["result"]["metrics"]["trades"] > 0 and res["result"]["breakdowns"]["equity"]
    lst = client.get("/api/jobs?kind=backtest").json()
    assert lst[0]["metrics"]["trades"] == res["result"]["metrics"]["trades"]


def test_deployment_arming_rules(client):
    _login(client)
    sid = client.post("/api/strategies", json={"name": "EMA test", "spec": example_strategy()}, headers=H).json()["id"]
    r = client.post("/api/deployments", json={"strategy_id": sid, "mode": "live", "risk": {"daily_loss_limit": 0}},
                    headers=H)
    assert r.status_code == 400  # live needs an account and a loss limit
    aid = client.post("/api/brokers", json={"broker": "upstox", "label": "main",
                                            "values": {"api_key": "k123456789", "api_secret": "s"}}, headers=H).json()["id"]
    accs = client.get("/api/brokers").json()["accounts"]
    assert accs[0]["fields"][1]["is_set"] and accs[0]["fields"][1]["value"] is None  # secrets never come back
    did = client.post("/api/deployments", json={"strategy_id": sid, "mode": "live", "account_id": aid,
                                                "risk": {"daily_loss_limit": 2000}}, headers=H).json()["id"]
    assert client.post(f"/api/deployments/{did}/arm", json={"confirm_name": "wrong"}, headers=H).status_code == 400
    r = client.post(f"/api/deployments/{did}/arm", json={"confirm_name": "EMA test"}, headers=H)
    assert r.status_code == 400 and "Log in" in r.json()["detail"]  # broker not logged in today
    client.post("/api/kill", json={"on": True}, headers=H)
    assert client.post(f"/api/deployments/{did}/start", headers=H).status_code == 400
    assert client.get("/api/deployments").json()["kill_switch"] is True
    client.post("/api/kill", json={"on": False}, headers=H)
    assert client.post(f"/api/deployments/{did}/start", headers=H).status_code == 200
