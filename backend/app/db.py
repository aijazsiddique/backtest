"""SQLite storage for app data (one user). WAL mode so the web app and the worker can share it."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterable, Optional

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
  totp_secret TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, ip TEXT);
CREATE TABLE IF NOT EXISTS login_attempts (ip TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS broker_accounts (
  id INTEGER PRIMARY KEY, broker TEXT NOT NULL, label TEXT NOT NULL, creds_enc TEXT NOT NULL,
  token_enc TEXT, token_expires REAL, status TEXT NOT NULL DEFAULT 'not_connected', last_error TEXT,
  last_login REAL, use_for_data INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS strategies (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, spec TEXT NOT NULL, notes TEXT, created REAL NOT NULL,
  updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, title TEXT, strategy_id INTEGER,
  params TEXT NOT NULL, progress INTEGER DEFAULT 0, total INTEGER DEFAULT 0, message TEXT, result TEXT, error TEXT,
  cancel_requested INTEGER DEFAULT 0, created REAL NOT NULL, started REAL, finished REAL);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, id);
CREATE TABLE IF NOT EXISTS deployments (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, strategy_id INTEGER NOT NULL, spec TEXT NOT NULL, params TEXT NOT NULL,
  mode TEXT NOT NULL, account_id INTEGER, status TEXT NOT NULL DEFAULT 'stopped', armed INTEGER NOT NULL DEFAULT 0,
  armed_day TEXT, risk TEXT NOT NULL, state TEXT, heartbeat REAL, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS positions (
  id INTEGER PRIMARY KEY, deployment_id INTEGER NOT NULL, mode TEXT NOT NULL, symbol TEXT, instrument_key TEXT,
  direction TEXT, side TEXT, opt_type TEXT, strike REAL, expiry TEXT, lots INTEGER, lot_size INTEGER, qty INTEGER,
  entry_time TEXT, entry_price REAL, exit_time TEXT, exit_price REAL, stop REAL, target REAL, best REAL,
  gross_pnl REAL, costs REAL, net_pnl REAL, exit_reason TEXT, status TEXT NOT NULL, meta TEXT);
CREATE INDEX IF NOT EXISTS positions_dep ON positions(deployment_id, status);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY, deployment_id INTEGER, position_id INTEGER, ts REAL NOT NULL, mode TEXT NOT NULL,
  broker TEXT, symbol TEXT, instrument_key TEXT, side TEXT, qty INTEGER, order_type TEXT, price REAL,
  status TEXT NOT NULL, broker_order_id TEXT, avg_price REAL, filled_qty INTEGER, request TEXT, response TEXT,
  error TEXT);
CREATE INDEX IF NOT EXISTS orders_dep ON orders(deployment_id, ts);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, level TEXT NOT NULL, source TEXT, deployment_id INTEGER, message TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
"""

_local = threading.local()


def connect() -> sqlite3.Connection:
    con = getattr(_local, "con", None)
    if con is None:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(settings.db_path, timeout=30, isolation_level=None, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        con.execute("PRAGMA foreign_keys=ON")
        _local.con = con
    return con


def init() -> None:
    connect().executescript(SCHEMA)


def reset_connection() -> None:
    con = getattr(_local, "con", None)
    if con is not None:
        con.close()
        _local.con = None


def q(sql: str, args: Iterable[Any] = ()) -> list[dict]:
    return [dict(r) for r in connect().execute(sql, tuple(args)).fetchall()]


def q1(sql: str, args: Iterable[Any] = ()) -> Optional[dict]:
    r = connect().execute(sql, tuple(args)).fetchone()
    return dict(r) if r else None


def ex(sql: str, args: Iterable[Any] = ()) -> int:
    cur = connect().execute(sql, tuple(args))
    return cur.lastrowid


@contextmanager
def tx():
    con = connect()
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def kv_get(key: str, default=None):
    r = q1("SELECT value FROM kv WHERE key=?", (key,))
    return json.loads(r["value"]) if r else default


def kv_set(key: str, value) -> None:
    ex("INSERT INTO kv(key,value,updated) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
       "updated=excluded.updated", (key, json.dumps(value), time.time()))


def log(message: str, level: str = "info", source: str = "app", deployment_id: Optional[int] = None) -> None:
    ex("INSERT INTO events(ts,level,source,deployment_id,message) VALUES(?,?,?,?,?)",
       (time.time(), level, source, deployment_id, message[:4000]))
