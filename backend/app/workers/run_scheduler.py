"""Dedicated APScheduler worker process for containerised deployments.

Run only one instance against a single database to avoid duplicate collection
and evaluation jobs. The web process should keep SCHEDULER_ENABLED=false when
this worker is used.
"""

from __future__ import annotations

import signal
import sys
import time

from app.core.config import get_settings
from app.core.env_validation import enforce_environment
from app.core.logging import configure_logging, get_logger
from app.db.session import check_database_connection
from app.workers.scheduler import start_scheduler, stop_scheduler

logger = get_logger(__name__)


def main() -> None:
    configure_logging()
    settings = get_settings()
    if settings.is_production:
        enforce_environment(settings)
    ok, status = check_database_connection()
    if not ok:
        logger.error("Scheduler cannot start: database connection failed (%s)", status)
        raise SystemExit(2)

    scheduler = start_scheduler(settings)
    if scheduler is None:
        logger.error("Scheduler failed to initialise")
        raise SystemExit(2)

    stopping = False

    def _handle_signal(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    logger.info("Dedicated scheduler worker running with %d jobs", len(scheduler.get_jobs()))
    try:
        while not stopping:
            time.sleep(1)
    finally:
        stop_scheduler()
        logger.info("Scheduler worker stopped")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Scheduler worker error: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
