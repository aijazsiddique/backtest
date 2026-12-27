"""Password hashing, sessions, TOTP for app login, and encryption of broker credentials."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Optional

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from . import db
from .config import settings

_ph = PasswordHasher()
SESSION_DAYS = 14
COOKIE = "bt_session"


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(h: str, pw: str) -> bool:
    try:
        return _ph.verify(h, pw)
    except (VerifyMismatchError, Exception):
        return False


def new_session(user_id: int, ip: str = "") -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.ex("INSERT INTO sessions(token,user_id,created,expires,ip) VALUES(?,?,?,?,?)",
          (_hash_token(token), user_id, now, now + SESSION_DAYS * 86400, ip))
    return token


def _hash_token(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def session_user(token: Optional[str]) -> Optional[dict]:
    if not token:
        return None
    s = db.q1("SELECT * FROM sessions WHERE token=?", (_hash_token(token),))
    if not s or s["expires"] < time.time():
        return None
    return db.q1("SELECT id, username, totp_secret IS NOT NULL AS has_totp FROM users WHERE id=?", (s["user_id"],))


def end_session(token: Optional[str]) -> None:
    if token:
        db.ex("DELETE FROM sessions WHERE token=?", (_hash_token(token),))


def too_many_attempts(ip: str) -> bool:
    cutoff = time.time() - 900
    db.ex("DELETE FROM login_attempts WHERE ts<?", (cutoff,))
    n = db.q1("SELECT COUNT(*) AS n FROM login_attempts WHERE ip=?", (ip,))["n"]
    return n >= 10


def record_failed(ip: str) -> None:
    db.ex("INSERT INTO login_attempts(ip,ts) VALUES(?,?)", (ip, time.time()))


def verify_totp(secret: str, code: str) -> bool:
    try:
        return pyotp.TOTP(secret).verify(str(code).strip(), valid_window=1)
    except Exception:
        return False


def check_setup_code(code: str) -> bool:
    return bool(settings.setup_code) and hmac.compare_digest(settings.setup_code.strip(), (code or "").strip())


# ---- encryption at rest -------------------------------------------------------------------------

def _fernet() -> Fernet:
    key = settings.enc_key
    if not key:
        # dev only: derive from the app secret so local runs work; production sets BT_ENC_KEY
        key = base64.urlsafe_b64encode(hashlib.sha256(settings.app_secret.encode()).digest()).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt(obj) -> str:
    return _fernet().encrypt(json.dumps(obj).encode()).decode()


def decrypt(blob: Optional[str]):
    if not blob:
        return None
    try:
        return json.loads(_fernet().decrypt(blob.encode()).decode())
    except InvalidToken:
        return None
