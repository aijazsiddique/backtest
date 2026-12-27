"""Web app: JSON API under /api and the built React app for every other path."""
from __future__ import annotations

import json
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

import pandas as pd
import pyotp
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from . import db, jobs, security
from .brokers import accounts
from .brokers.upstox import Upstox
from .config import ensure_dirs, settings
from .data import downloader, store
from .data.instruments import UNDERLYINGS
from .engine import bars as barlib
from .engine.costs import CostModel
from .engine.features.registry import catalog
from .engine.optimize import OBJECTIVES
from .engine.spec import Strategy, example_strategy
from .live import risk

@asynccontextmanager
async def lifespan(_app):
    ensure_dirs()
    db.init()
    if not db.q1("SELECT 1 FROM users") and settings.setup_code:
        print(f"bt: no account yet. First-login setup code: {settings.setup_code}", flush=True)
    yield


app = FastAPI(title="bt.aijaz.cloud", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
STATIC = Path(__file__).resolve().parent.parent / "static"


@app.middleware("http")
async def headers(request: Request, call_next):
    # simple CSRF guard: state-changing API calls must come from our own JS (custom header + same-site cookie)
    if request.url.path.startswith("/api/") and request.method in ("POST", "PUT", "DELETE", "PATCH"):
        if request.headers.get("x-requested-with") != "bt":
            return JSONResponse({"detail": "missing request header"}, status_code=403)
    resp = await call_next(request)
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "same-origin"
    return resp


def _ip(request: Request) -> str:
    return (request.headers.get("x-forwarded-for") or request.client.host or "").split(",")[0].strip()


def user(request: Request) -> dict:
    u = security.session_user(request.cookies.get(security.COOKIE))
    if not u:
        raise HTTPException(401, "Please log in")
    return u


def _set_cookie(resp: Response, token: str):
    resp.set_cookie(security.COOKIE, token, max_age=security.SESSION_DAYS * 86400, httponly=True,
                    secure=settings.secure_cookies, samesite="lax", path="/")


# ---- auth -----------------------------------------------------------------------------------------

class SetupIn(BaseModel):
    setup_code: str
    username: str
    password: str


class LoginIn(BaseModel):
    username: str
    password: str
    totp: Optional[str] = None


@app.get("/api/health")
def health():
    hb = db.kv_get("worker_heartbeat", 0)
    return {"ok": True, "worker_alive": time.time() - float(hb or 0) < 30}


@app.get("/api/auth/state")
def auth_state(request: Request):
    has_user = bool(db.q1("SELECT 1 FROM users"))
    u = security.session_user(request.cookies.get(security.COOKIE))
    return {"setup_needed": not has_user, "logged_in": bool(u), "user": u}


@app.post("/api/auth/setup")
def auth_setup(body: SetupIn, request: Request, response: Response):
    if db.q1("SELECT 1 FROM users"):
        raise HTTPException(400, "Already set up")
    if security.too_many_attempts(_ip(request)):
        raise HTTPException(429, "Too many attempts; wait 15 minutes")
    if not security.check_setup_code(body.setup_code):
        security.record_failed(_ip(request))
        raise HTTPException(403, "Wrong setup code")
    if len(body.password) < 10:
        raise HTTPException(400, "Use a password of at least 10 characters")
    uid = db.ex("INSERT INTO users(username,password_hash,created) VALUES(?,?,?)",
                (body.username.strip(), security.hash_password(body.password), time.time()))
    _set_cookie(response, security.new_session(uid, _ip(request)))
    db.log("Account created", source="auth")
    return {"ok": True}


@app.post("/api/auth/login")
def auth_login(body: LoginIn, request: Request, response: Response):
    ip = _ip(request)
    if security.too_many_attempts(ip):
        raise HTTPException(429, "Too many attempts; wait 15 minutes")
    u = db.q1("SELECT * FROM users WHERE username=?", (body.username.strip(),))
    if not u or not security.verify_password(u["password_hash"], body.password):
        security.record_failed(ip)
        raise HTTPException(401, "Wrong username or password")
    if u["totp_secret"]:
        if not body.totp:
            return {"ok": False, "totp_required": True}
        if not security.verify_totp(u["totp_secret"], body.totp):
            security.record_failed(ip)
            raise HTTPException(401, "Wrong authenticator code")
    _set_cookie(response, security.new_session(u["id"], ip))
    return {"ok": True}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response):
    security.end_session(request.cookies.get(security.COOKIE))
    response.delete_cookie(security.COOKIE, path="/")
    return {"ok": True}


class PasswordIn(BaseModel):
    current: str
    new: str


@app.post("/api/auth/password")
def change_password(body: PasswordIn, u=Depends(user)):
    row = db.q1("SELECT * FROM users WHERE id=?", (u["id"],))
    if not security.verify_password(row["password_hash"], body.current):
        raise HTTPException(400, "Current password is wrong")
    if len(body.new) < 10:
        raise HTTPException(400, "Use a password of at least 10 characters")
    db.ex("UPDATE users SET password_hash=? WHERE id=?", (security.hash_password(body.new), u["id"]))
    return {"ok": True}


@app.post("/api/auth/totp/start")
def totp_start(u=Depends(user)):
    secret = pyotp.random_base32()
    db.kv_set(f"totp_pending:{u['id']}", secret)
    return {"secret": secret, "uri": pyotp.TOTP(secret).provisioning_uri(name=u["username"], issuer_name="bt.aijaz.cloud")}


class CodeIn(BaseModel):
    code: str


@app.post("/api/auth/totp/confirm")
def totp_confirm(body: CodeIn, u=Depends(user)):
    secret = db.kv_get(f"totp_pending:{u['id']}")
    if not secret or not security.verify_totp(secret, body.code):
        raise HTTPException(400, "That code did not match; try the newest one")
    db.ex("UPDATE users SET totp_secret=? WHERE id=?", (secret, u["id"]))
    db.kv_set(f"totp_pending:{u['id']}", None)
    return {"ok": True}


@app.post("/api/auth/totp/disable")
def totp_disable(body: PasswordIn, u=Depends(user)):
    row = db.q1("SELECT * FROM users WHERE id=?", (u["id"],))
    if not security.verify_password(row["password_hash"], body.current):
        raise HTTPException(400, "Password is wrong")
    db.ex("UPDATE users SET totp_secret=NULL WHERE id=?", (u["id"],))
    return {"ok": True}


# ---- brokers --------------------------------------------------------------------------------------

class BrokerIn(BaseModel):
    broker: str
    label: str
    values: dict[str, Any] = {}
    use_for_data: Optional[bool] = None


@app.get("/api/brokers")
def brokers_list(u=Depends(user)):
    return {"accounts": [accounts.public_view(r) for r in db.q("SELECT * FROM broker_accounts ORDER BY id")],
            "fields": accounts.FIELDS, "redirect_uri": accounts.default_redirect(),
            "server_ip": __import__("os").environ.get("BT_PUBLIC_IP", "31.97.188.108")}


@app.post("/api/brokers")
def brokers_add(body: BrokerIn, u=Depends(user)):
    try:
        aid = accounts.save(body.broker, body.label or body.broker, body.values)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"id": aid}


@app.put("/api/brokers/{aid}")
def brokers_update(aid: int, body: BrokerIn, u=Depends(user)):
    row = accounts.get_row(aid)
    accounts.save(row["broker"], body.label or row["label"], body.values, account_id=aid)
    if body.use_for_data is not None:
        db.ex("UPDATE broker_accounts SET use_for_data=? WHERE id=?", (1 if body.use_for_data else 0, aid))
    return {"ok": True}


@app.delete("/api/brokers/{aid}")
def brokers_delete(aid: int, u=Depends(user)):
    if db.q1("SELECT 1 FROM deployments WHERE account_id=? AND status='running'", (aid,)):
        raise HTTPException(400, "Stop the strategies that use this account first")
    db.ex("DELETE FROM broker_accounts WHERE id=?", (aid,))
    return {"ok": True}


@app.post("/api/brokers/{aid}/login")
def brokers_login(aid: int, u=Depends(user)):
    try:
        accounts.login(aid)
    except Exception as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/brokers/{aid}/logout")
def brokers_logout(aid: int, u=Depends(user)):
    db.ex("UPDATE broker_accounts SET token_enc=NULL, token_expires=NULL, status='not_connected' WHERE id=?", (aid,))
    return {"ok": True}


@app.get("/api/brokers/{aid}/authorize")
def brokers_authorize(aid: int, u=Depends(user)):
    row = accounts.get_row(aid)
    if row["broker"] != "upstox":
        raise HTTPException(400, "Only Upstox uses the browser login")
    state = secrets.token_urlsafe(16)
    db.kv_set(f"oauth_state:{state}", {"aid": aid, "ts": time.time()})
    creds = security.decrypt(row["creds_enc"]) or {}
    return {"url": Upstox(creds).authorize_url(state)}


@app.get("/api/brokers/upstox/callback")
def upstox_callback(request: Request, code: str = "", state: str = ""):
    if not security.session_user(request.cookies.get(security.COOKIE)):
        return RedirectResponse("/login?next=/settings")
    st = db.kv_get(f"oauth_state:{state}")
    if not st or time.time() - st["ts"] > 900:
        return RedirectResponse("/settings?broker_error=expired")
    db.kv_set(f"oauth_state:{state}", None)
    try:
        row = accounts.get_row(int(st["aid"]))
        tok = Upstox(security.decrypt(row["creds_enc"]) or {}).exchange_code(code)
        accounts.store_token(row["id"], tok)
        db.log(f"Upstox account '{row['label']}' logged in", source="broker")
    except Exception as e:
        db.log(f"Upstox login failed: {e}", "error", "broker")
        return RedirectResponse("/settings?broker_error=login_failed")
    return RedirectResponse("/settings?broker_ok=1")


@app.get("/api/brokers/{aid}/check")
def brokers_check(aid: int, u=Depends(user)):
    try:
        b = accounts.client(aid)
        f = b.funds()
    except Exception as e:
        raise HTTPException(400, f"Connection check failed: {e}")
    return {"ok": True, "funds": f}


# ---- settings -------------------------------------------------------------------------------------

@app.get("/api/settings/costs")
def costs_get(u=Depends(user)):
    return CostModel.from_dict(db.kv_get("costs")).to_dict()


@app.put("/api/settings/costs")
def costs_put(body: dict, u=Depends(user)):
    cm = CostModel.from_dict(body)
    db.kv_set("costs", cm.to_dict())
    return cm.to_dict()


@app.get("/api/catalog")
def get_catalog(u=Depends(user)):
    c = catalog()
    c["objectives"] = OBJECTIVES
    c["underlyings"] = {k: {"label": v.label, "strike_step": v.strike_step} for k, v in UNDERLYINGS.items()}
    return c


@app.get("/api/events")
def events(u=Depends(user), limit: int = 200, deployment_id: Optional[int] = None):
    if deployment_id:
        return db.q("SELECT * FROM events WHERE deployment_id=? ORDER BY id DESC LIMIT ?", (deployment_id, limit))
    return db.q("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))


# ---- data -----------------------------------------------------------------------------------------

@app.get("/api/data/coverage")
def data_coverage(u=Depends(user)):
    return [store.coverage(k) for k in UNDERLYINGS]


class DownloadIn(BaseModel):
    underlying: str
    start: str
    end: str
    account_id: Optional[int] = None
    strikes_each_side: int = 10
    with_options: bool = True
    with_futures: bool = True
    days_before_expiry: int = 8
    recent: bool = False


@app.post("/api/data/download")
def data_download(body: DownloadIn, u=Depends(user)):
    kind = "download_recent" if body.recent else "download"
    jid = jobs.enqueue(kind, body.model_dump(), title=f"Download {body.underlying} {body.start} to {body.end}")
    return {"job_id": jid}


@app.post("/api/data/demo")
def data_demo(u=Depends(user)):
    return {"job_id": jobs.enqueue("demo_data", {"days": 60}, title="Make demo data")}


@app.post("/api/data/import")
async def data_import(underlying: str = Form(...), kind: str = Form(...), lot_size: Optional[int] = Form(None),
                      file: UploadFile = File(...), u=Depends(user)):
    if underlying not in UNDERLYINGS or kind not in ("index", "fut", "option"):
        raise HTTPException(400, "underlying must be NIFTY or SENSEX; kind index, fut or option")
    content = await file.read()
    if len(content) > 200 * 1024 * 1024:
        raise HTTPException(400, "File is larger than 200 MB; split it")
    try:
        return downloader.import_csv(underlying, kind, content, lot_size)
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/api/data/candles")
def data_candles(underlying: str, start: str, end: str, tf: int = 5, kind: str = "index", u=Depends(user)):
    df = store.read_series(underlying, kind, start, end)
    if df.empty:
        return []
    if tf > 1:
        m1 = barlib.add_session_fields(barlib.merge_index_fut(df, None) if kind == "index" else
                                       barlib.merge_index_fut(df, df))
        df = barlib.resample(m1, tf)
    df = df.tail(20000)
    return [{"time": int(pd.Timestamp(t).timestamp()), "open": round(o, 2), "high": round(h, 2), "low": round(l, 2),
             "close": round(c, 2)} for t, o, h, l, c in zip(df["ts"], df["open"], df["high"], df["low"], df["close"])]


@app.get("/api/data/option")
def data_option(underlying: str, expiry: str, strike: float, opt_type: str, day: str, u=Depends(user)):
    df = store.read_option(underlying, expiry, strike, opt_type)
    d = pd.Timestamp(day).normalize()
    df = df[(df["ts"] >= d) & (df["ts"] < d + pd.Timedelta(days=1))]
    return [{"time": int(pd.Timestamp(t).timestamp()), "open": o, "high": h, "low": l, "close": c}
            for t, o, h, l, c in zip(df["ts"], df["open"], df["high"], df["low"], df["close"])]


@app.get("/api/data/expiries")
def data_expiries(underlying: str, u=Depends(user)):
    return [str(pd.Timestamp(e).date()) for e in store.expiries(underlying)]


# ---- strategies -----------------------------------------------------------------------------------

class StrategyIn(BaseModel):
    name: str
    spec: dict
    notes: Optional[str] = None


def _validate(spec: dict) -> Strategy:
    try:
        return Strategy(**spec)
    except ValidationError as e:
        raise HTTPException(400, "Strategy is not valid: " + "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()[:6]))


@app.get("/api/strategies")
def strat_list(u=Depends(user)):
    rows = db.q("SELECT id, name, notes, created, updated, spec FROM strategies ORDER BY updated DESC")
    for r in rows:
        s = json.loads(r.pop("spec"))
        r["underlying"], r["timeframe"] = s.get("underlying"), s.get("timeframe")
    return rows


@app.get("/api/strategies/example")
def strat_example(u=Depends(user)):
    return example_strategy()


@app.get("/api/strategies/{sid}")
def strat_get(sid: int, u=Depends(user)):
    r = db.q1("SELECT * FROM strategies WHERE id=?", (sid,))
    if not r:
        raise HTTPException(404, "Not found")
    r["spec"] = json.loads(r["spec"])
    return r


@app.post("/api/strategies")
def strat_create(body: StrategyIn, u=Depends(user)):
    s = _validate({**body.spec, "name": body.name})
    now = time.time()
    sid = db.ex("INSERT INTO strategies(name,spec,notes,created,updated) VALUES(?,?,?,?,?)",
                (body.name, s.model_dump_json(), body.notes, now, now))
    return {"id": sid}


@app.put("/api/strategies/{sid}")
def strat_update(sid: int, body: StrategyIn, u=Depends(user)):
    s = _validate({**body.spec, "name": body.name})
    db.ex("UPDATE strategies SET name=?, spec=?, notes=?, updated=? WHERE id=?",
          (body.name, s.model_dump_json(), body.notes, time.time(), sid))
    return {"ok": True}


@app.delete("/api/strategies/{sid}")
def strat_delete(sid: int, u=Depends(user)):
    if db.q1("SELECT 1 FROM deployments WHERE strategy_id=? AND status='running'", (sid,)):
        raise HTTPException(400, "This strategy is running; stop it first")
    db.ex("DELETE FROM strategies WHERE id=?", (sid,))
    return {"ok": True}


# ---- backtests and optimizations ------------------------------------------------------------------

class RunIn(BaseModel):
    strategy_id: Optional[int] = None
    spec: Optional[dict] = None
    start: str
    end: str
    params: dict = {}
    capital: float = 100000.0
    space: dict = {}
    method: str = "grid"
    n_trials: int = 100
    objective: str = "net_pnl"
    min_trades: int = 10
    train_fraction: float = 0.7
    train_days: int = 60
    test_days: int = 20


def _spec_for(body: RunIn) -> tuple[dict, Optional[int], str]:
    if body.spec:
        s = _validate(body.spec)
        return json.loads(s.model_dump_json()), body.strategy_id, s.name
    if body.strategy_id:
        r = db.q1("SELECT * FROM strategies WHERE id=?", (body.strategy_id,))
        if not r:
            raise HTTPException(404, "Strategy not found")
        return json.loads(r["spec"]), r["id"], r["name"]
    raise HTTPException(400, "Give a strategy")


@app.post("/api/runs/{kind}")
def run_create(kind: str, body: RunIn, u=Depends(user)):
    if kind not in ("backtest", "optimize", "walkforward"):
        raise HTTPException(404, "Unknown run type")
    spec, sid, name = _spec_for(body)
    if pd.Timestamp(body.end) < pd.Timestamp(body.start):
        raise HTTPException(400, "End date is before start date")
    params = body.model_dump()
    params["strategy"] = spec
    if kind != "backtest":
        if not body.space:
            raise HTTPException(400, "Pick at least one parameter range to search")
        if body.objective not in OBJECTIVES:
            raise HTTPException(400, "Unknown goal")
    label = {"backtest": "Backtest", "optimize": "Optimize", "walkforward": "Walk-forward"}[kind]
    jid = jobs.enqueue(kind, params, title=f"{label}: {name} ({body.start} to {body.end})", strategy_id=sid)
    return {"job_id": jid}


@app.get("/api/jobs")
def jobs_list(u=Depends(user), kind: Optional[str] = None, strategy_id: Optional[int] = None, limit: int = 100):
    sql = "SELECT id, kind, status, title, strategy_id, progress, total, message, error, created, started, finished FROM jobs"
    cond, args = [], []
    if kind:
        cond.append("kind=?")
        args.append(kind)
    if strategy_id:
        cond.append("strategy_id=?")
        args.append(strategy_id)
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    rows = db.q(sql, args)
    # headline numbers for finished backtests
    for r in rows:
        if r["status"] == "done" and r["kind"] == "backtest":
            res = db.q1("SELECT result FROM jobs WHERE id=?", (r["id"],))
            try:
                r["metrics"] = json.loads(res["result"]).get("metrics")
            except Exception:
                pass
    return rows


@app.get("/api/jobs/{jid}")
def job_get(jid: int, u=Depends(user)):
    r = db.q1("SELECT * FROM jobs WHERE id=?", (jid,))
    if not r:
        raise HTTPException(404, "Not found")
    r["params"] = json.loads(r["params"])
    r["result"] = json.loads(r["result"]) if r["result"] else None
    return r


@app.post("/api/jobs/{jid}/cancel")
def job_cancel(jid: int, u=Depends(user)):
    db.ex("UPDATE jobs SET cancel_requested=1 WHERE id=?", (jid,))
    db.ex("UPDATE jobs SET status='cancelled', finished=? WHERE id=? AND status='queued'", (time.time(), jid))
    return {"ok": True}


@app.delete("/api/jobs/{jid}")
def job_delete(jid: int, u=Depends(user)):
    db.ex("DELETE FROM jobs WHERE id=? AND status IN ('done','error','cancelled')", (jid,))
    return {"ok": True}


# ---- deployments (paper and live) -----------------------------------------------------------------

class DeployIn(BaseModel):
    name: Optional[str] = None
    strategy_id: int
    params: dict = {}
    mode: str = "paper"
    account_id: Optional[int] = None
    risk: dict = {}


MODES = ("paper", "shadow", "sandbox", "live")


@app.get("/api/deployments")
def dep_list(u=Depends(user)):
    rows = db.q("SELECT * FROM deployments ORDER BY id DESC")
    for r in rows:
        r["params"] = json.loads(r["params"] or "{}")
        r["risk"] = json.loads(r["risk"] or "{}")
        r["state"] = json.loads(r["state"] or "{}")
        r.pop("spec", None)
        r["day_pnl"] = risk.day_pnl(r["id"])
        r["open_position"] = db.q1("SELECT * FROM positions WHERE deployment_id=? AND status='open'", (r["id"],))
        r["armed_today"] = bool(r["armed"]) and r["armed_day"] == risk.today_str()
    return {"deployments": rows, "kill_switch": risk.kill_switch_on(), "live_enabled": settings.live_trading_enabled,
            "worker_alive": health()["worker_alive"]}


@app.post("/api/deployments")
def dep_create(body: DeployIn, u=Depends(user)):
    if body.mode not in MODES:
        raise HTTPException(400, "mode must be paper, shadow, sandbox or live")
    s = db.q1("SELECT * FROM strategies WHERE id=?", (body.strategy_id,))
    if not s:
        raise HTTPException(404, "Strategy not found")
    if body.mode in ("sandbox", "live") and not body.account_id:
        raise HTTPException(400, "Choose a broker account for sandbox or live")
    if body.mode == "sandbox":
        row = accounts.get_row(body.account_id)
        if row["broker"] != "upstox":
            raise HTTPException(400, "Sandbox orders work only with an Upstox account")
    lim = risk.RiskLimits.from_dict(body.risk)
    if body.mode == "live" and lim.daily_loss_limit <= 0:
        raise HTTPException(400, "Live mode needs a daily loss limit")
    now = time.time()
    did = db.ex("INSERT INTO deployments(name,strategy_id,spec,params,mode,account_id,status,armed,risk,created,updated) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (body.name or s["name"], s["id"], s["spec"], json.dumps(body.params), body.mode, body.account_id,
                 "stopped", 0, json.dumps(lim.to_dict()), now, now))
    db.log(f"Deployment created in {body.mode} mode", source="deploy", deployment_id=did)
    return {"id": did}


@app.put("/api/deployments/{did}")
def dep_update(did: int, body: DeployIn, u=Depends(user)):
    d = db.q1("SELECT * FROM deployments WHERE id=?", (did,))
    if not d:
        raise HTTPException(404, "Not found")
    if d["status"] == "running":
        raise HTTPException(400, "Stop it before changing settings")
    lim = risk.RiskLimits.from_dict(body.risk)
    if body.mode == "live" and lim.daily_loss_limit <= 0:
        raise HTTPException(400, "Live mode needs a daily loss limit")
    s = db.q1("SELECT * FROM strategies WHERE id=?", (body.strategy_id,))
    db.ex("UPDATE deployments SET name=?, spec=?, params=?, mode=?, account_id=?, risk=?, armed=0, updated=? WHERE id=?",
          (body.name or d["name"], s["spec"] if s else d["spec"], json.dumps(body.params), body.mode, body.account_id,
           json.dumps(lim.to_dict()), time.time(), did))
    return {"ok": True}


@app.post("/api/deployments/{did}/start")
def dep_start(did: int, u=Depends(user)):
    d = db.q1("SELECT * FROM deployments WHERE id=?", (did,))
    if not d:
        raise HTTPException(404, "Not found")
    if risk.kill_switch_on():
        raise HTTPException(400, "Turn the kill switch off first")
    db.ex("UPDATE deployments SET status='running', updated=? WHERE id=?", (time.time(), did))
    db.log("Started", source="deploy", deployment_id=did)
    return {"ok": True}


@app.post("/api/deployments/{did}/stop")
def dep_stop(did: int, u=Depends(user)):
    db.ex("UPDATE deployments SET status='stopped', armed=0, updated=? WHERE id=?", (time.time(), did))
    db.log("Stopped (an open position stays open; use Close position to exit it)", source="deploy", deployment_id=did)
    return {"ok": True}


class ArmIn(BaseModel):
    confirm_name: str


@app.post("/api/deployments/{did}/arm")
def dep_arm(did: int, body: ArmIn, u=Depends(user)):
    d = db.q1("SELECT * FROM deployments WHERE id=?", (did,))
    if not d:
        raise HTTPException(404, "Not found")
    if d["mode"] != "live":
        raise HTTPException(400, "Only live mode needs arming")
    if body.confirm_name.strip() != d["name"].strip():
        raise HTTPException(400, "Type the strategy name exactly to arm it")
    lim = risk.RiskLimits.from_dict(json.loads(d["risk"]))
    try:
        risk.check_live_allowed({**d, "armed": 1, "armed_day": risk.today_str()}, lim)
    except risk.RiskBlocked as e:
        raise HTTPException(400, str(e))
    acc = accounts.get_row(d["account_id"]) if d["account_id"] else None
    if not acc or (acc.get("token_expires") or 0) < time.time():
        raise HTTPException(400, "Log in to the broker account for today first")
    db.ex("UPDATE deployments SET armed=1, armed_day=?, updated=? WHERE id=?", (risk.today_str(), time.time(), did))
    db.log(f"ARMED for live trading today (max {lim.max_lots_per_order} lots, daily loss limit {lim.daily_loss_limit:.0f})",
           "warning", "deploy", did)
    return {"ok": True}


@app.post("/api/deployments/{did}/disarm")
def dep_disarm(did: int, u=Depends(user)):
    db.ex("UPDATE deployments SET armed=0, updated=? WHERE id=?", (time.time(), did))
    db.log("Disarmed", source="deploy", deployment_id=did)
    return {"ok": True}


@app.post("/api/deployments/{did}/close")
def dep_close(did: int, u=Depends(user)):
    db.kv_set(f"close_request:{did}", True)
    db.log("Close position requested", source="deploy", deployment_id=did)
    return {"ok": True}


@app.delete("/api/deployments/{did}")
def dep_delete(did: int, u=Depends(user)):
    d = db.q1("SELECT * FROM deployments WHERE id=?", (did,))
    if d and d["status"] == "running":
        raise HTTPException(400, "Stop it first")
    if db.q1("SELECT 1 FROM positions WHERE deployment_id=? AND status='open'", (did,)):
        raise HTTPException(400, "It has an open position; close it first")
    db.ex("DELETE FROM deployments WHERE id=?", (did,))
    return {"ok": True}


@app.get("/api/deployments/{did}/detail")
def dep_detail(did: int, u=Depends(user)):
    d = db.q1("SELECT * FROM deployments WHERE id=?", (did,))
    if not d:
        raise HTTPException(404, "Not found")
    d["spec"] = json.loads(d["spec"])
    d["params"] = json.loads(d["params"] or "{}")
    d["risk"] = json.loads(d["risk"] or "{}")
    d["state"] = json.loads(d["state"] or "{}")
    return {"deployment": d,
            "positions": db.q("SELECT * FROM positions WHERE deployment_id=? ORDER BY id DESC LIMIT 300", (did,)),
            "orders": db.q("SELECT * FROM orders WHERE deployment_id=? ORDER BY id DESC LIMIT 300", (did,)),
            "events": db.q("SELECT * FROM events WHERE deployment_id=? ORDER BY id DESC LIMIT 200", (did,)),
            "day_pnl": risk.day_pnl(did)}


class KillIn(BaseModel):
    on: bool


@app.post("/api/kill")
def kill(body: KillIn, u=Depends(user)):
    risk.set_kill_switch(body.on, "from the web app")
    if body.on:
        db.ex("UPDATE deployments SET armed=0")
    return {"kill_switch": body.on}


# ---- the React app --------------------------------------------------------------------------------

if (STATIC / "assets").exists():
    app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")


@app.get("/{path:path}")
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404, "Not found")
    f = STATIC / path
    if path and f.is_file() and STATIC in f.resolve().parents:
        return FileResponse(f)
    index = STATIC / "index.html"
    if index.exists():
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return JSONResponse({"detail": "frontend not built"}, status_code=404)
