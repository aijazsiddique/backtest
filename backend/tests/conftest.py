import os
import shutil
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix="bt-test-")
os.environ["BT_DATA_DIR"] = _TMP
os.environ["BT_SETUP_CODE"] = "test-setup-code"
os.environ["BT_APP_SECRET"] = "test-secret"

from app import config  # noqa: E402

config.settings.data_dir = config.Path(_TMP)
config.settings.setup_code = "test-setup-code"


@pytest.fixture(scope="session")
def demo_data():
    from app.config import ensure_dirs
    from app.data import demo
    from app import db
    ensure_dirs()
    db.init()
    demo.generate("NIFTY", start="2026-06-01", days=30, seed=3)
    return _TMP


@pytest.fixture()
def fresh_db():
    from app import db
    db.reset_connection()
    if config.settings.db_path.exists():
        for suffix in ("", "-wal", "-shm"):
            p = config.Path(str(config.settings.db_path) + suffix)
            if p.exists():
                p.unlink()
    db.init()
    yield
    db.reset_connection()


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TMP, ignore_errors=True)
