"""Worker process: runs queued jobs and steps the paper/live runners.

Jobs run one at a time in a child thread so a long optimization never delays the live runners."""
from __future__ import annotations

import logging
import signal
import threading
import time

from . import db, jobs
from .brokers import accounts
from .config import ensure_dirs
from .live import runner

log = logging.getLogger("bt.worker")
_stop = threading.Event()


def job_loop():
    db.reset_connection()
    while not _stop.is_set():
        try:
            job = jobs.claim()
            if job:
                jobs.execute(job)
                continue
        except Exception as e:  # keep the loop alive
            log.exception("job loop error: %s", e)
        _stop.wait(1.5)


def daily_logins():
    """Before the open, log in every broker account that can log in by itself (TOTP)."""
    from .live.risk import ist_now
    done_day = ""
    db.reset_connection()
    while not _stop.is_set():
        now = ist_now()
        day = now.strftime("%Y-%m-%d")
        if now.weekday() < 5 and (now.hour, now.minute) >= (8, 45) and done_day != day:
            for a in db.q("SELECT id, broker, label FROM broker_accounts"):
                try:
                    accounts.client(a["id"], auto_login=True)
                except Exception as e:
                    db.log(f"Morning login for {a['broker']} '{a['label']}' did not work: {e}", "warning", "broker")
            done_day = day
        _stop.wait(30)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    ensure_dirs()
    db.init()
    jobs.recover_stuck()
    signal.signal(signal.SIGTERM, lambda *_: _stop.set())
    signal.signal(signal.SIGINT, lambda *_: _stop.set())
    threading.Thread(target=job_loop, name="jobs", daemon=True).start()
    threading.Thread(target=daily_logins, name="logins", daemon=True).start()
    db.log("Worker started", source="worker")
    while not _stop.is_set():
        t = time.time()
        try:
            db.kv_set("worker_heartbeat", t)
            runner.tick_all()
        except Exception as e:
            log.exception("runner tick failed: %s", e)
        _stop.wait(max(0.5, 3.0 - (time.time() - t)))
    db.log("Worker stopped", source="worker")


if __name__ == "__main__":
    main()
