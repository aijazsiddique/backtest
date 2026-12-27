"""App settings, read from environment variables (set in /docker/bt/.env on the VPS)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("BT_DATA_DIR", "./data")))
    app_secret: str = field(default_factory=lambda: _env("BT_APP_SECRET", "dev-secret-change-me"))
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt broker credentials at rest
    enc_key: str = field(default_factory=lambda: _env("BT_ENC_KEY", ""))
    setup_code: str = field(default_factory=lambda: _env("BT_SETUP_CODE", ""))
    public_url: str = field(default_factory=lambda: _env("BT_PUBLIC_URL", "http://localhost:8000"))
    secure_cookies: bool = field(default_factory=lambda: _env("BT_SECURE_COOKIES", "false").lower() == "true")
    # A safety valve: when false, the live order path refuses to send anything to a broker.
    live_trading_enabled: bool = field(default_factory=lambda: _env("BT_LIVE_TRADING_ENABLED", "true").lower() == "true")
    log_level: str = field(default_factory=lambda: _env("BT_LOG_LEVEL", "info"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "bt.sqlite3"

    @property
    def candles_dir(self) -> Path:
        return self.data_dir / "candles"

    @property
    def ticks_dir(self) -> Path:
        return self.data_dir / "ticks"


settings = Settings()


def ensure_dirs() -> None:
    for p in (settings.data_dir, settings.candles_dir, settings.ticks_dir):
        p.mkdir(parents=True, exist_ok=True)
