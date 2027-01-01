"""APScheduler background jobs with reliability, lease protection and observability.

Jobs:
- collect_news, evaluate_outcomes, refresh_prices (core)
- retry_due_jobs (bounded exponential-backoff retries)
- expire_worker_leases (Colab lease cleanup)
- evaluate_alerts (in-app alert refresh)
- scheduler_heartbeat (lease renewal + job recovery)
- telegram_dispatch (per-user Telegram deliveries via platform bot or personal bot)
- telegram_market_scan (Indian market price/quality scans)
- telegram_briefings (daily/weekly digests)
- telegram_daily_disclaimer (once-per-day SEBI disclaimer per eligible subscriber)
- telegram_poll (local-dev polling mode only; NOT scheduled in webhook mode)

Duplicate protection uses a single-row DB lease, so two scheduler processes
cannot run the same tasks concurrently. Timezone is UTC throughout.

Session discipline:
- Every job opens its own SessionLocal and closes it in a ``finally`` block.
- Sessions are held for the shortest possible time; no DB session is held
  across external API calls (Telegram, market data providers, etc.).
- ``SafeSession`` is preferred for short read/write transactions.
- Connection pool exhaustion is retried with exponential backoff.
"""

from __future__ import annotations

import asyncio
import socket
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError, TimeoutError as SATimeoutError

from app.core.config import Settings, get_settings
from app.core.logging import get_logger, log_event
from app.db.base import utcnow
from app.db.session import (
    SessionLocal,
    SafeSession,
    engine,
    pool_checkout_timeout_retry,
    pool_status,
)
from app.models.market import Exchange, Instrument
from app.models.operations import JobExecution, SchedulerLease
from app.models.sources import Source
from app.models.user import WatchlistItem
from app.services.outcomes import OutcomeService
from app.services.reliability import AlertService, JobReliabilityService, build_alerts

logger = get_logger(__name__)

def _load_host_id() -> str:
    """Load or generate a persistent host ID for lease ownership.

    The host ID is persisted to a file so it survives restarts/redeploys.
    A fresh UUID is generated only on first use.
    """
    try:
        if _host_id_file.exists():
            return _host_id_file.read_text().strip()
    except Exception:
        pass
    new_id = f"{socket.gethostname()[:100]}-{uuid.uuid4().hex[:6]}"
    try:
        _host_id_file.write_text(new_id)
    except Exception:
        pass
    return new_id


_scheduler = None
_host_id_file = Path(__file__).resolve().parents[2] / ".scheduler_host_id"
_host_id = _load_host_id()
_job_stats: dict[str, dict[str, Any]] = {}
_startup_info: dict[str, Any] = {"stale_recovered": 0, "duplicate_rejected": False}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def collect_job(settings: Settings) -> dict:
    from app.services.ingestion import IngestionService

    with SafeSession(settings) as db:
        service = IngestionService(db, settings)
        sources = db.scalars(select(Source).where(Source.enabled.is_(True))).all()
        runs = []
        for source in sources:
            try:
                since = datetime.now(timezone.utc) - timedelta(hours=3)
                run = await service.run_source(source, since=since, limit=50, commit=True, force=False)
                runs.append({
                    "source": source.key,
                    "status": run.status,
                    "outcome": run.outcome,
                    "documents_ingested": run.documents_ingested,
                    "errors": run.errors,
                })
                log_event(
                    logger, 20, "Scheduled collection finished", component="ingestion",
                    status=run.status, provider=source.key,
                    records_processed=run.documents_ingested, records_rejected=run.errors,
                )
            except Exception:
                logger.exception("Scheduled collection failed for %s", source.key)
                db.rollback()
                runs.append({"source": source.key, "status": "failed"})
        return {
            "records_processed": sum(r.get("documents_ingested", 0) for r in runs),
            "records_rejected": sum(r.get("errors", 0) for r in runs),
            "sources": len(runs),
            "runs": runs,
        }


async def evaluate_job(settings: Settings) -> dict:
    with SafeSession(settings) as db:
        result = OutcomeService(db, settings).evaluate_pending(limit=200)
        logger.info("Outcome evaluation: %s", result)
        return result if isinstance(result, dict) else {"result": str(result)}


async def price_job(settings: Settings) -> dict:
    if not (settings.angelone_configured or settings.enable_yahoo_prices):
        return {
            "skipped": True,
            "reason": "No price provider enabled (configure ANGELONE_* credentials or ENABLE_YAHOO_PRICES)",
        }
    from app.services.market_data import make_price_ingestion_service, provider_key_for

    with SafeSession(settings) as db:
        instrument_ids = db.scalars(select(WatchlistItem.instrument_id).distinct()).all()
        instruments = db.scalars(
            select(Instrument).where(Instrument.id.in_(instrument_ids)).limit(20)
        ).all() if instrument_ids else []
        processed = 0
        failed = 0
        by_provider: dict[str, int] = {}
        for instrument in instruments:
            exchange = db.get(Exchange, instrument.exchange_id) if instrument.exchange_id else None
            exchange_code = exchange.code if exchange else ""
            key = provider_key_for(settings, exchange_code, ticker=instrument.ticker)
            try:
                service = make_price_ingestion_service(
                    db, settings, exchange_code=exchange_code, ticker=instrument.ticker
                )
                await service.fetch_and_store(instrument)
                processed += 1
                by_provider[key] = by_provider.get(key, 0) + 1
            except Exception as exc:
                failed += 1
                logger.warning(
                    "Price refresh failed for %s (provider=%s): %s",
                    instrument.ticker, key, sanitize_error(exc),
                )
                db.rollback()
            if key == "angelone":
                # Conservative pacing to respect SmartAPI per-second rate limits.
                await asyncio.sleep(max(0.0, 1.0 / max(0.1, settings.angelone_rate_limit_per_second)))
        return {"records_processed": processed, "records_failed": failed, "providers": by_provider}


async def telegram_dispatch_job(settings: Settings) -> dict:
    from app.services.telegram import get_bot_client_for_user
    from app.services.telegram_client import TelegramError
    from app.services.telegram_dispatch import process_pending

    with SafeSession(settings) as db:
        try:
            if not settings.telegram_configured:
                try:
                    from sqlalchemy import func
                    from app.models.telegram import TelegramBotConfig

                    has_personal = db.scalar(
                        select(func.count()).select_from(TelegramBotConfig).where(TelegramBotConfig.status == "active")
                    )
                except Exception:
                    db.rollback()
                    has_personal = 0
                if not has_personal:
                    return {"skipped": True, "reason": "no telegram bot configured for any account"}

            # Per-account resolution: each delivery is sent through its owner's
            # personal bot token when configured, else the platform bot.
            def _client_for_user(user_id: str):
                return get_bot_client_for_user(db, settings, user_id)

            result = await process_pending(db, settings, _client_for_user, limit=20)
            # Centralized group stream via the platform bot (all priorities).
            if (settings.telegram_group_chat_id or "").strip() and settings.telegram_configured:
                from app.services.telegram_client import get_telegram_client
                from app.services.telegram_dispatch import process_group_pending

                result["group"] = await process_group_pending(db, settings, get_telegram_client(settings), limit=20)
            return result
        except TelegramError as exc:
            logger.warning("Telegram dispatch job failed: %s", sanitize_error(exc))
            return {"skipped": True, "error": sanitize_error(exc)}


async def telegram_market_scan_job(settings: Settings) -> dict:
    if not settings.telegram_configured:
        return {"skipped": True, "reason": "TELEGRAM_BOT_TOKEN is not configured"}
    from app.services.telegram_dispatch import scan_market_movements

    with SafeSession(settings) as db:
        return scan_market_movements(db, settings)


async def telegram_briefings_job(settings: Settings) -> dict:
    if not settings.telegram_configured:
        return {"skipped": True, "reason": "TELEGRAM_BOT_TOKEN is not configured"}
    from app.services.telegram_dispatch import run_briefings

    with SafeSession(settings) as db:
        return run_briefings(db, settings)


async def telegram_daily_disclaimer_job(settings: Settings) -> dict:
    from app.services.telegram import get_bot_client_for_user

    with SafeSession(settings) as db:
        if not settings.telegram_configured:
            try:
                from sqlalchemy import func

                from app.models.telegram import TelegramBotConfig

                has_personal = db.scalar(
                    select(func.count()).select_from(TelegramBotConfig).where(TelegramBotConfig.status == "active")
                )
            except Exception:
                db.rollback()
                has_personal = 0
            if not has_personal:
                return {"skipped": True, "reason": "no telegram bot configured for any account"}
        from app.services.telegram_disclaimer import run_daily_disclaimer

        def _client_for_user(user_id: str):
            return get_bot_client_for_user(db, settings, user_id)

        return await run_daily_disclaimer(db, settings, _client_for_user)


_poll_offset: int | None = None


async def telegram_poll_job(settings: Settings) -> dict:
    """Local-development polling mode (production should use the webhook).

    This job is only registered when ``TELEGRAM_MODE=polling``. In webhook
    mode it is never scheduled, so it never makes Telegram API calls or
    holds DB connections.
    """
    global _poll_offset
    if not settings.telegram_configured:
        return {"skipped": True, "reason": "TELEGRAM_BOT_TOKEN is not configured"}
    if settings.telegram_mode != "polling":
        return {"skipped": True, "reason": "TELEGRAM_MODE is not polling"}
    from app.services.telegram_client import TelegramError, get_telegram_client
    from app.services.telegram_commands import handle_update

    with SafeSession(settings) as db:
        try:
            client = get_telegram_client(settings)
            updates = await client.get_updates(offset=_poll_offset, timeout=0)
            for update in updates:
                update_id = update.get("update_id")
                if isinstance(update_id, int):
                    _poll_offset = update_id + 1
                try:
                    await handle_update(db, settings, client, update)
                    db.commit()
                except TelegramError:
                    db.rollback()
                    logger.warning("Telegram poll reply failed for update %s", update_id)
            return {"updates": len(updates)}
        except TelegramError as exc:
            logger.warning("Telegram polling failed: %s", sanitize_error(exc))
            return {"skipped": True, "error": sanitize_error(exc)}


async def retry_due_job(settings: Settings) -> dict:
    """Re-run due retries using the registered handler for each job name."""
    with SafeSession(settings) as db:
        reliability = JobReliabilityService(db, settings, host_id=_host_id)
        due = reliability.due_retries(limit=20)
        executed = 0
        for row in due:
            handler = JOB_HANDLERS.get(row.job_name)
            if handler is None:
                log_event(logger, 30, "No handler registered for retryable job", component="jobs",
                          job_id=row.id, job_name=row.job_name, status="failed")
                row.status = "failed"
                row.finished_at = utcnow()
                row.next_retry_at = None
                row.error = "No handler registered for retry"
                db.commit()
                continue
            # Claim the due retry with a conditional update. Concurrent retry
            # pollers cannot both own the same row; its retry counter and
            # idempotency key remain attached to the original execution.
            now = utcnow()
            claimed = db.execute(
                update(JobExecution)
                .where(
                    JobExecution.id == row.id,
                    JobExecution.status == "retry_scheduled",
                    JobExecution.next_retry_at <= now,
                )
                .values(status="running", next_retry_at=None)
            )
            if claimed.rowcount != 1:
                db.rollback()
                continue
            db.commit()
            await reliability.run_job(
                row.job_name, lambda h=handler, s=settings: h(s),
                retry_execution_id=row.id,
            )
            executed += 1
        return {"records_processed": executed, "retries_executed": executed}


async def expire_worker_leases_job(settings: Settings) -> dict:
    from app.services.colab import ColabService

    with SafeSession(settings) as db:
        expired = ColabService(db, settings)._expire_leases()
        if expired:
            db.commit()
            log_event(logger, 30, "Expired Colab job leases returned to queue", component="workers",
                      status="warning", expired_leases=expired)
        return {"records_processed": expired, "expired_leases": expired}


async def evaluate_alerts_job(settings: Settings) -> dict:
    with SafeSession(settings) as db:
        from app.services.health import check_database, check_migrations

        db_health, _ = check_database(db, settings)
        if db_health.state != "HEALTHY":
            raise RuntimeError("Database unavailable during alert evaluation")
        migration_health, _ = check_migrations(db, settings)
        alerts = AlertService(db, settings).refresh(
            database_ok=db_health.state == "HEALTHY",
            migration_ok=bool(migration_health and migration_health.state == "HEALTHY"),
        )
        return {"records_processed": len(alerts), "active_alerts": len(alerts)}


async def scalper_alert_sweep_job(settings: Settings) -> dict:
    """Rate-limited Scalper alert evaluation over rules' instruments.

    Stale/unavailable snapshots never fire (enforced in process_alerts), so the
    sweep is safe to run outside market hours. Telegram delivery is queued via
    the existing dispatch pipeline; this job never places orders.
    """
    if not (getattr(settings, "angelone_enabled", False) and settings.angelone_configured):
        return {"skipped": True, "reason": "Angel One not configured", "triggered": 0}
    from app.models.scalper import ScalperAlert
    from app.services.scalper.alerts import process_alerts
    from app.services.scalper.market import ScalperMarketService

    with SafeSession(settings) as db:
        alert_rows = db.scalars(
            select(ScalperAlert).where(ScalperAlert.enabled.is_(True))
        ).all()
        instrument_ids = {a.instrument_id for a in alert_rows if a.instrument_id}
        if not instrument_ids:
            return {"rules": len(alert_rows), "instruments": 0, "triggered": 0}
        instruments = list(db.scalars(
            select(Instrument).where(Instrument.id.in_(instrument_ids))
        ).all())[:25]
        service = ScalperMarketService(db, settings)
        quotes, quote_error = await service.fetch_quotes(instruments)
        snapshots = []
        for instrument in instruments:
            try:
                snapshots.append(await service.build_snapshot(
                    instrument, "5m",
                    quote=quotes.get(instrument.id), quote_error=quote_error,
                ))
            except Exception as exc:  # one bad symbol must not kill the sweep
                logger.warning("Scalper snapshot failed for %s: %s", instrument.ticker, sanitize_error(exc))
        triggered = process_alerts(db, settings, snapshots)
        return {
            "rules": len(alert_rows),
            "instruments": len(instruments),
            "snapshots": len(snapshots),
            "triggered": len(triggered),
        }


async def scheduler_heartbeat_job(settings: Settings) -> dict:
    with SafeSession(settings) as db:
        acquire_or_renew_lease(db, settings)
        recovered = JobReliabilityService(db, settings, host_id=_host_id).recover_stale_jobs()
        _startup_info["stale_recovered"] += recovered
        return {"records_processed": recovered}


# Handler registry used both by APScheduler and by retry recovery after restarts.
JOB_HANDLERS: dict[str, Any] = {
    "collect_news": collect_job,
    "evaluate_outcomes": evaluate_job,
    "refresh_prices": price_job,
    "retry_due_jobs": retry_due_job,
    "expire_worker_leases": expire_worker_leases_job,
    "evaluate_alerts": evaluate_alerts_job,
    "scalper_alert_sweep": scalper_alert_sweep_job,
    "scheduler_heartbeat": scheduler_heartbeat_job,
    "telegram_dispatch": telegram_dispatch_job,
    "telegram_market_scan": telegram_market_scan_job,
    "telegram_briefings": telegram_briefings_job,
    "telegram_daily_disclaimer": telegram_daily_disclaimer_job,
    "telegram_poll": telegram_poll_job,
}

JOB_INTERVALS: dict[str, tuple[str, int]] = {
    "collect_news": ("minutes", 30),
    "evaluate_outcomes": ("minutes", 60),
    "refresh_prices": ("minutes", 1440),
    "retry_due_jobs": ("minutes", 1),
    "expire_worker_leases": ("minutes", 2),
    "evaluate_alerts": ("minutes", 5),
    "scalper_alert_sweep": ("minutes", 5),
    "scheduler_heartbeat": ("minutes", 1),
    "telegram_dispatch": ("seconds", 30),
    "telegram_market_scan": ("minutes", 15),
    "telegram_briefings": ("minutes", 15),
    "telegram_daily_disclaimer": ("minutes", 15),
    "telegram_poll": ("seconds", 30),
}


def acquire_or_renew_lease(db: Any, settings: Settings) -> bool:
    """Return True if this host owns (or acquired) the singleton scheduler lease.

    Returns False (never raises) if the lease row cannot be read, so callers
    can skip the job instead of crashing.
    """
    now = utcnow()
    expires = now + timedelta(seconds=settings.scheduler_lease_seconds)
    try:
        row = db.get(SchedulerLease, "singleton")
    except Exception:
        log_event(logger, 30, "Scheduler lease read failed", component="scheduler",
                  status="error", host_id=_host_id)
        return False
    if row is None:
        db.add(SchedulerLease(
            id="singleton", owner_host=_host_id,
            acquired_at=now, heartbeat_at=now, lease_expires_at=expires,
        ))
        try:
            db.commit()
        except IntegrityError:
            # Two cold-starting replicas may both observe no lease row. The
            # unique singleton key elects one; the loser rereads and fails
            # closed rather than crashing into duplicate scheduled work.
            db.rollback()
            winner = db.get(SchedulerLease, "singleton")
            _startup_info["duplicate_rejected"] = True
            return bool(winner and winner.owner_host == _host_id)
        log_event(logger, 20, "Scheduler lease acquired", component="scheduler",
                  status="success", host_id=_host_id)
        return True
    if row.owner_host == _host_id:
        row.heartbeat_at = now
        row.lease_expires_at = expires
        db.commit()
        return True
    if _aware(row.lease_expires_at) and _aware(row.lease_expires_at) > now:
        log_event(logger, 30, "Duplicate scheduler rejected (lease held by another host)",
                  component="scheduler", status="skipped", host_id=_host_id, owner_host=row.owner_host)
        _startup_info["duplicate_rejected"] = True
        return False
    # Conditional takeover is atomic: two processes that both observed the
    # expired row cannot both become scheduler owners.
    claimed = db.execute(
        update(SchedulerLease)
        .where(
            SchedulerLease.id == "singleton",
            SchedulerLease.lease_expires_at <= now,
        )
        .values(
            owner_host=_host_id, acquired_at=now,
            heartbeat_at=now, lease_expires_at=expires,
        )
    )
    if claimed.rowcount == 1:
        db.commit()
        log_event(logger, 30, "Expired scheduler lease taken over", component="scheduler",
                  status="success", host_id=_host_id)
        return True
    db.rollback()
    winner = db.get(SchedulerLease, "singleton")
    _startup_info["duplicate_rejected"] = True
    log_event(logger, 30, "Scheduler lease takeover lost to another process",
              component="scheduler", status="skipped", host_id=_host_id,
              owner_host=winner.owner_host if winner else None)
    winner_expires = _aware(winner.lease_expires_at) if winner else None
    return bool(winner and winner.owner_host == _host_id and winner_expires and winner_expires > now)


def _wrapped(job_name: str):
    async def _run(settings: Settings | None = None):
        settings = settings or get_settings()
        # Use SafeSession so the session is always closed, even if the job
        # raises or the lease check fails.
        with SafeSession(settings) as db:
            # Revalidate ownership before every task, not only at startup. If
            # the heartbeat missed its renewal window, fail closed and let the
            # current lease owner continue without duplicate scheduled work.
            try:
                lease_ok = acquire_or_renew_lease(db, settings)
            except Exception as exc:
                log_event(logger, 30, "Scheduler lease acquisition failed, skipping job",
                          component="scheduler", job_name=job_name, status="skipped",
                          error=sanitize_error(exc))
                return None
            if not lease_ok:
                log_event(logger, 30, "Scheduled task skipped without scheduler lease",
                          component="scheduler", job_name=job_name, status="skipped")
                return None
            reliability = JobReliabilityService(db, settings, host_id=_host_id)
            job_id = f"{job_name}:{int(utcnow().timestamp())}"
            result = await reliability.run_job(
                job_name, lambda: JOB_HANDLERS[job_name](settings),
                job_id=job_id, max_retries=3, timeout_seconds=settings.job_timeout_seconds,
            )
            stats = _job_stats.setdefault(job_name, {"runs": 0, "misfires": 0, "failures": 0})
            stats["runs"] += 1
            if result.execution.status in {"failed", "timeout"}:
                stats["failures"] += 1
            stats["last_status"] = result.execution.status
            stats["last_run_at"] = utcnow().isoformat()
            return result.outcome
    return _run


def start_scheduler(settings: Settings):
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    try:
        from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        from apscheduler.triggers.interval import IntervalTrigger
    except ImportError as exc:
        logger.warning(
            "APScheduler import failed (%s: %s); scheduler disabled",
            type(exc).__name__, sanitize_error(exc),
        )
        return None

    with SessionLocal() as db:
        if acquire_or_renew_lease(db, settings):
            _startup_info["stale_recovered"] = JobReliabilityService(
                db, settings, host_id=_host_id
            ).recover_stale_jobs()
        else:
            # Do not give up permanently over a startup lease race (e.g. the
            # previous deploy still holding the lease during rollout): every
            # wrapped job revalidates the lease before running, and the
            # heartbeat job takes over atomically once the lease expires.
            # Returning without starting APScheduler here would defeat that
            # takeover (no heartbeat would ever run), so start anyway and let
            # the per-job lease guard fail closed until ownership is ours.
            logger.warning(
                "Scheduler lease held by another host at startup; starting anyway "
                "(jobs self-guard, heartbeat will take over after expiry)"
            )

    scheduler = AsyncIOScheduler(timezone="UTC")

    def _on_event(event):
        name = getattr(event, "job_id", "unknown")
        stats = _job_stats.setdefault(name, {"runs": 0, "misfires": 0, "failures": 0})
        if event.code == EVENT_JOB_MISSED:
            stats["misfires"] += 1
            log_event(logger, 30, "Scheduled job misfired", component="scheduler",
                      job_name=name, status="misfire")
        elif event.code == EVENT_JOB_ERROR:
            stats["failures"] += 1
            log_event(logger, 40, "Scheduled job raised an unhandled error", component="scheduler",
                      job_name=name, status="failure", error=str(sanitize_error(event.exception)))

    scheduler.add_listener(_on_event, EVENT_JOB_MISSED | EVENT_JOB_ERROR)

    for name, (unit, interval) in JOB_INTERVALS.items():
        # telegram_poll only runs in polling mode; in webhook mode it would
        # waste resources and unnecessarily hit the DB for lease acquisition.
        if name == "telegram_poll" and settings.telegram_mode != "polling":
            continue
        if name == "collect_news":
            interval = settings.ingestion_interval_minutes
        elif name == "evaluate_outcomes":
            interval = settings.evaluation_interval_minutes
        elif name == "refresh_prices":
            interval = settings.price_refresh_interval_minutes
        elif name == "telegram_dispatch":
            interval = settings.telegram_dispatch_interval_seconds
        elif name == "telegram_market_scan":
            interval = settings.telegram_market_scan_interval_minutes
        elif name == "telegram_daily_disclaimer":
            interval = settings.telegram_disclaimer_interval_minutes
        elif name == "telegram_poll":
            interval = settings.telegram_poll_interval_seconds
        scheduler.add_job(
            _wrapped(name),
            IntervalTrigger(**{unit: max(1, interval)}, timezone="UTC"),
            args=[settings],
            id=name,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
            replace_existing=True,
        )
    scheduler.start()
    _scheduler = scheduler
    log_event(logger, 20, "Scheduler started", component="scheduler", status="success",
              host_id=_host_id, jobs=len(scheduler.get_jobs()), timezone="UTC")
    return scheduler


def sanitize_error(exc: Exception | None) -> str:
    from app.core.logging import sanitize_log_text

    return sanitize_log_text(f"{type(exc).__name__}: {exc}" if exc else "")[:500]


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        log_event(logger, 20, "Scheduler stopped", component="scheduler", host_id=_host_id)


def get_scheduler_status(db: Any, settings: Settings) -> dict[str, Any]:
    """Observable scheduler state including DB lease and per-job outcomes."""
    lease = db.get(SchedulerLease, "singleton")
    now = utcnow()
    lease_valid = bool(
        lease and _aware(lease.lease_expires_at) and _aware(lease.lease_expires_at) > now
    )
    jobs = []
    for name, (unit, default_interval) in JOB_INTERVALS.items():
        interval = default_interval
        if name == "collect_news":
            interval = settings.ingestion_interval_minutes
        elif name == "evaluate_outcomes":
            interval = settings.evaluation_interval_minutes
        elif name == "refresh_prices":
            interval = settings.price_refresh_interval_minutes
        elif name == "telegram_dispatch":
            interval = settings.telegram_dispatch_interval_seconds
        elif name == "telegram_market_scan":
            interval = settings.telegram_market_scan_interval_minutes
        elif name == "telegram_daily_disclaimer":
            interval = settings.telegram_disclaimer_interval_minutes
        elif name == "telegram_poll":
            interval = settings.telegram_poll_interval_seconds
        stats = _job_stats.get(name, {})
        latest = db.scalar(
            select(JobExecution).where(JobExecution.job_name == name)
            .order_by(JobExecution.started_at.desc()).limit(1)
        )
        jobs.append({
            "name": name,
            "interval_minutes": round(interval / 60, 2) if unit == "seconds" else interval,
            "timezone": "UTC",
            "max_instances": 1, "coalesce": True, "misfire_grace_seconds": 300,
            "misfires": stats.get("misfires", 0), "failures": stats.get("failures", 0),
            "last_status": latest.status if latest else stats.get("last_status"),
            "last_run_at": latest.started_at.isoformat() if latest else stats.get("last_run_at"),
            "retry_count": latest.retry_count if latest else 0,
        })
    running = _scheduler is not None and _scheduler.running
    return {
        "enabled": settings.scheduler_enabled,
        "running": running,
        "host_id": _host_id,
        "lease_owner": lease.owner_host if lease else None,
        "lease_expires_at": lease.lease_expires_at.isoformat() if lease else None,
        "lease_valid": lease_valid,
        "duplicate_protection": lease_valid and running and lease.owner_host == _host_id if lease else False,
        "stale_recovered": _startup_info["stale_recovered"],
        "duplicate_rejected": _startup_info["duplicate_rejected"],
        "timezone": "UTC",
        "jobs": jobs,
    }
