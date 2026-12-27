"""Broker accounts saved in the app: encrypted credentials, daily sessions, and client construction."""
from __future__ import annotations

import time
from typing import Optional

from .. import db, security
from ..config import settings
from .angel import Angel
from .base import Broker, NotLoggedIn
from .upstox import Upstox

FIELDS = {
    "upstox": [
        {"key": "api_key", "label": "API key", "secret": False, "required": True},
        {"key": "api_secret", "label": "API secret", "secret": True, "required": True},
        {"key": "redirect_uri", "label": "Redirect URL", "secret": False, "required": False},
        {"key": "pin", "label": "6-digit PIN (optional, for login without a browser)", "secret": True, "required": False},
        {"key": "totp_secret", "label": "TOTP secret (optional)", "secret": True, "required": False},
        {"key": "sandbox_token", "label": "Sandbox token (optional)", "secret": True, "required": False},
    ],
    "angel": [
        {"key": "api_key", "label": "API key", "secret": False, "required": True},
        {"key": "client_code", "label": "Client code", "secret": False, "required": True},
        {"key": "mpin", "label": "MPIN", "secret": True, "required": True},
        {"key": "totp_secret", "label": "TOTP secret", "secret": True, "required": True},
    ],
}


def default_redirect() -> str:
    return settings.public_url.rstrip("/") + "/api/brokers/upstox/callback"


def public_view(row: dict) -> dict:
    creds = security.decrypt(row["creds_enc"]) or {}
    fields = []
    for f in FIELDS.get(row["broker"], []):
        v = creds.get(f["key"])
        shown = None
        if v and not f["secret"]:
            shown = v if f["key"] != "api_key" else (v[:4] + "…" + v[-3:] if len(v) > 8 else "set")
        fields.append({**f, "is_set": bool(v), "value": shown})
    logged_in = bool(row.get("token_enc")) and (row.get("token_expires") or 0) > time.time()
    return {"id": row["id"], "broker": row["broker"], "label": row["label"], "status": row["status"],
            "logged_in": logged_in, "token_expires": row.get("token_expires"), "last_error": row.get("last_error"),
            "last_login": row.get("last_login"), "use_for_data": bool(row.get("use_for_data")), "fields": fields,
            "redirect_uri": creds.get("redirect_uri") or default_redirect() if row["broker"] == "upstox" else None}


def save(broker: str, label: str, values: dict, account_id: Optional[int] = None) -> int:
    if broker not in FIELDS:
        raise ValueError("broker must be upstox or angel")
    allowed = {f["key"] for f in FIELDS[broker]}
    if account_id:
        row = db.q1("SELECT * FROM broker_accounts WHERE id=?", (account_id,))
        if not row:
            raise ValueError("account not found")
        creds = security.decrypt(row["creds_enc"]) or {}
    else:
        creds = {}
    for k, v in (values or {}).items():
        if k in allowed and v not in (None, ""):
            creds[k] = str(v).strip()
    if broker == "upstox" and not creds.get("redirect_uri"):
        creds["redirect_uri"] = default_redirect()
    enc = security.encrypt(creds)
    if account_id:
        db.ex("UPDATE broker_accounts SET creds_enc=?, label=? WHERE id=?", (enc, label, account_id))
        return account_id
    return db.ex("INSERT INTO broker_accounts(broker,label,creds_enc,status,created) VALUES(?,?,?,?,?)",
                 (broker, label, enc, "not_connected", time.time()))


def get_row(account_id: int) -> dict:
    row = db.q1("SELECT * FROM broker_accounts WHERE id=?", (account_id,))
    if not row:
        raise ValueError(f"broker account {account_id} not found")
    return row


def client(account_id: int, sandbox: bool = False, auto_login: bool = True) -> Broker:
    row = get_row(account_id)
    creds = security.decrypt(row["creds_enc"]) or {}
    token = security.decrypt(row["token_enc"]) if row.get("token_enc") and (row.get("token_expires") or 0) > time.time() else None
    if row["broker"] == "upstox":
        b: Broker = Upstox(creds, token=(token or {}).get("access_token"), sandbox=sandbox)
    else:
        b = Angel(creds, token=token)
    if not b.is_logged_in() and auto_login and not sandbox:
        login(account_id, b)
    return b


def login(account_id: int, b: Optional[Broker] = None) -> dict:
    row = get_row(account_id)
    if b is None:
        b = client(account_id, auto_login=False)
    try:
        tok = b.login()
    except NotLoggedIn as e:
        db.ex("UPDATE broker_accounts SET status='needs_login', last_error=? WHERE id=?", (str(e), account_id))
        raise
    except Exception as e:
        db.ex("UPDATE broker_accounts SET status='error', last_error=? WHERE id=?", (str(e)[:500], account_id))
        raise
    store_token(account_id, tok)
    db.log(f"{row['broker']} account '{row['label']}' logged in", source="broker")
    return {"ok": True}


def store_token(account_id: int, tok: dict) -> None:
    db.ex("UPDATE broker_accounts SET token_enc=?, token_expires=?, status='connected', last_error=NULL, "
          "last_login=? WHERE id=?", (security.encrypt(tok), float(tok.get("expires") or time.time() + 6 * 3600),
                                     time.time(), account_id))


def data_account(broker: Optional[str] = None) -> Optional[int]:
    sql = "SELECT id FROM broker_accounts WHERE use_for_data=1"
    args: tuple = ()
    if broker:
        sql += " AND broker=?"
        args = (broker,)
    r = db.q1(sql + " ORDER BY id LIMIT 1", args)
    return r["id"] if r else None
