"""Regression tests for Telegram poll job + scheduler lease behavior.

Covers:
- telegram_poll job must NOT be scheduled in webhook mode
- telegram_poll job MUST be scheduled in polling mode
- acquire_or_renew_lease must handle DB.get() failures gracefully (return False, not raise)
- _wrapped must skip jobs when lease acquisition fails (not crash)
- Other jobs continue functioning when telegram_poll misbehaves
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import asyncio
import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.db.base import utcnow
from app.models.operations import SchedulerLease
from app.workers import scheduler as scheduler_module


def _async_run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Poll job scheduling in webhook vs polling mode
# --------------------------------------------------------------------------- #

def _run_scheduler_sync(settings):
    """Run start_scheduler inside an async context, inspect jobs, then stop."""
    async def _run():
        scheduler = scheduler_module.start_scheduler(settings)
        try:
            job_ids = {job.id for job in scheduler.get_jobs()}
            return scheduler, job_ids
        finally:
            scheduler_module.stop_scheduler()
    return _async_run(_run())


def test_telegram_poll_not_scheduled_in_webhook_mode():
    """In production (webhook mode), telegram_poll must not be registered as a job.
    Running it wastes resources and unnecessarily hits the DB for lease acquisition."""
    settings = get_settings().model_copy(
        update={
            "telegram_bot_token": "999999:test-bot-token",
            "telegram_mode": "webhook",
        }
    )
    _scheduler, job_ids = _run_scheduler_sync(settings)
    assert "telegram_poll" not in job_ids, (
        "telegram_poll must not be scheduled in webhook mode; found: "
        f"{sorted(job_ids)}"
    )


def test_telegram_poll_scheduled_in_polling_mode():
    """In polling mode, telegram_poll must be registered as a job."""
    settings = get_settings().model_copy(
        update={
            "telegram_bot_token": "999999:test-bot-token",
            "telegram_mode": "polling",
        }
    )
    _scheduler, job_ids = _run_scheduler_sync(settings)
    assert "telegram_poll" in job_ids, (
        "telegram_poll must be scheduled in polling mode; found: "
        f"{sorted(job_ids)}"
    )


def test_other_jobs_still_scheduled_in_webhook_mode():
    """Other telegram jobs (dispatch, market_scan, briefings) must still run
    in webhook mode even though telegram_poll is skipped."""
    settings = get_settings().model_copy(
        update={
            "telegram_bot_token": "999999:test-bot-token",
            "telegram_mode": "webhook",
        }
    )
    _scheduler, job_ids = _run_scheduler_sync(settings)
    assert "telegram_dispatch" in job_ids
    assert "telegram_market_scan" in job_ids
    assert "telegram_briefings" in job_ids


# --------------------------------------------------------------------------- #
# Lease acquisition failure handling
# --------------------------------------------------------------------------- #

def test_acquire_or_renew_lease_returns_false_on_db_get_failure(db):
    """If db.get(SchedulerLease, "singleton") raises, acquire_or_renew_lease
    must return False (not propagate the exception)."""
    settings = get_settings()

    # Pre-seed a lease so the row exists
    db.add(
        SchedulerLease(
            id="singleton",
            owner_host="other-host",
            acquired_at=utcnow(),
            heartbeat_at=utcnow(),
            lease_expires_at=utcnow() + timedelta(seconds=600),
        )
    )
    db.commit()

    # Make db.get() raise OperationalError
    def boom(*args, **kwargs):
        raise OperationalError("connection lost", None, None)

    with patch.object(db.__class__, "get", boom):
        result = scheduler_module.acquire_or_renew_lease(db, settings)
        assert result is False, "acquire_or_renew_lease must return False on DB.get failure"


def test_wrapped_skips_job_when_lease_acquisition_fails(db, monkeypatch):
    """_wrapped must skip the job (return None) when acquire_or_renew_lease
    raises, rather than letting the exception kill the job."""
    from app.workers.scheduler import _wrapped

    settings = get_settings()

    # Make acquire_or_renew_lease raise
    def boom(*args, **kwargs):
        raise OperationalError("connection lost", None, None)

    monkeypatch.setattr(scheduler_module, "acquire_or_renew_lease", boom)

    result = _async_run(_wrapped("telegram_poll")(settings))
    assert result is None, "_wrapped must return None when lease acquisition fails"
