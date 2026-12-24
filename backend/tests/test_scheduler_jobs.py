"""Scheduler wiring regressions: jobs must actually fire with their settings.

Two production bugs these pin:
- ``add_job`` passed no ``args``, so APScheduler invoked the wrapped runner
  with no ``settings`` argument and every job crashed with TypeError before
  recording anything (all ``last_run_at`` stayed null).
- ``start_scheduler`` returned ``None`` permanently when the DB lease was
  held by another host at boot (deploy rollout race), even though wrapped
  jobs already self-guard on the lease and the heartbeat can take over.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import utcnow
from app.models.operations import JobExecution, SchedulerLease
from app.workers import scheduler as scheduler_module


def test_scheduler_fires_registered_job(db):
    settings = get_settings().model_copy(
        update={"telegram_bot_token": "", "telegram_dispatch_interval_seconds": 1}
    )

    async def _run() -> int:
        scheduler = scheduler_module.start_scheduler(settings)
        assert scheduler is not None
        assert scheduler.running
        try:
            for _ in range(40):
                db.rollback()  # drop snapshot so the scheduler session's writes are visible
                count = db.scalar(
                    select(JobExecution.id).where(JobExecution.job_name == "telegram_dispatch").limit(1)
                )
                if count:
                    return 1
                await asyncio.sleep(0.25)
            return 0
        finally:
            scheduler_module.stop_scheduler()

    assert asyncio.run(_run()) == 1


def test_scheduler_starts_even_when_lease_held_elsewhere(db):
    now = utcnow()
    db.add(
        SchedulerLease(
            id="singleton",
            owner_host="other-host",
            acquired_at=now,
            heartbeat_at=now,
            lease_expires_at=now + timedelta(seconds=600),
        )
    )
    db.commit()
    settings = get_settings()

    async def _run() -> bool:
        scheduler = scheduler_module.start_scheduler(settings)
        try:
            return scheduler is not None and scheduler.running
        finally:
            scheduler_module.stop_scheduler()

    assert asyncio.run(_run()) is True
