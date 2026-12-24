"""Job reliability (retries, idempotency, timeouts, recovery) and in-app alerts."""

from __future__ import annotations

import asyncio
import inspect
import socket
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConnectorNotConfigured, ConnectorUnavailable, ValidationFailure
from app.core.logging import get_logger, log_context, log_event, sanitize_log_text
from app.db.base import new_uuid, utcnow
from app.models.ai import MLJob
from app.models.market import PriceBar
from app.models.operations import JobExecution, OperationalAlert, SchedulerLease
from app.models.sources import Source, SourceRun
from app.services.audit import record_audit

logger = get_logger(__name__)

class PermanentJobError(Exception):
    """Non-retryable job failure (validation, configuration, permission)."""


PERMANENT_ERRORS = (
    PermanentJobError,
    ConnectorNotConfigured,
    ConnectorUnavailable,
    ValidationFailure,
    ValueError,
    TypeError,
    KeyError,
    PermissionError,
)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def retry_delay(attempt: int, settings: Settings) -> int:
    """Exponential backoff in seconds for the given 1-based retry attempt."""
    return min(settings.job_retry_max_seconds, settings.job_retry_base_seconds * (2 ** max(0, attempt - 1)))


def extract_counts(result: Any) -> tuple[int, int]:
    """Best-effort extraction of (records_processed, records_rejected)."""
    if result is None:
        return 0, 0
    if isinstance(result, dict):
        processed = result.get("records_processed", result.get("documents_ingested", result.get("sources", 0)))
        rejected = result.get("records_rejected", result.get("errors", result.get("rejected", 0)))
        return int(processed or 0), int(rejected or 0)
    processed = getattr(result, "records_processed", None)
    rejected = getattr(result, "records_rejected", None)
    return int(processed or 0), int(rejected or 0)


@dataclass
class JobResult:
    execution: JobExecution
    skipped: bool = False
    outcome: Any = None


class JobReliabilityService:
    def __init__(self, db: Session, settings: Settings, *, host_id: str | None = None):
        self.db = db
        self.settings = settings
        self.host_id = host_id or socket.gethostname()[:128]

    def _find_duplicate(self, job_name: str, idempotency_key: str | None, allow_concurrent: bool) -> JobExecution | None:
        now = utcnow()
        if idempotency_key:
            existing = self.db.scalar(
                select(JobExecution).where(JobExecution.idempotency_key == idempotency_key)
            )
            if existing is not None and existing.status in {"running", "success", "retry_scheduled"}:
                return existing
        if not allow_concurrent:
            running = self.db.scalars(
                select(JobExecution).where(
                    JobExecution.job_name == job_name,
                    JobExecution.status == "running",
                ).order_by(JobExecution.started_at.desc())
            ).all()
            for row in running:
                started = _aware(row.started_at)
                if started and (now - started).total_seconds() < self.settings.job_stale_after_seconds:
                    return row
        return None

    async def run_job(
        self,
        job_name: str,
        handler: Callable[[], Any | Awaitable[Any]],
        *,
        job_id: str | None = None,
        job_type: str = "scheduled",
        provider: str | None = None,
        resource_id: str | None = None,
        idempotency_key: str | None = None,
        max_retries: int | None = None,
        timeout_seconds: int | None = None,
        allow_concurrent: bool = False,
        retry_execution_id: str | None = None,
        record_audit_entry: bool = True,
    ) -> JobResult:
        """Execute an attempt with duplicate protection and bounded retries.

        Due retries reuse their original execution row so retry_count and
        idempotency survive process restarts instead of resetting per attempt.
        """
        if retry_execution_id:
            execution = self.db.get(JobExecution, retry_execution_id)
            if execution is None or execution.status != "running":
                raise ValueError("Retry execution was not atomically claimed")
            job_name = execution.job_name
            job_id = execution.job_id
            job_type = "retry"
            provider = execution.provider
            resource_id = execution.resource_id
            idempotency_key = execution.idempotency_key
            started = _aware(execution.started_at) or utcnow()
            execution.error = None
            execution.next_retry_at = None
        else:
            duplicate = self._find_duplicate(job_name, idempotency_key, allow_concurrent)
            if duplicate is not None:
                log_event(
                    logger, 20, "Duplicate job execution skipped",
                    component="jobs", job_name=job_name, job_id=duplicate.id,
                    provider=provider, status="skipped", idempotency_key=idempotency_key,
                )
                return JobResult(execution=duplicate, skipped=True)

            max_retries = max_retries if max_retries is not None else 3
            started = utcnow()
            execution = JobExecution(
                id=new_uuid(),
                job_name=job_name,
                job_id=job_id,
                job_type=job_type,
                provider=provider,
                resource_id=resource_id,
                host_id=self.host_id,
                idempotency_key=idempotency_key,
                started_at=started,
                status="running",
                retry_count=0,
                max_retries=int(max_retries or 0),
            )
            self.db.add(execution)
            try:
                self.db.flush()
            except IntegrityError:
                self.db.rollback()
                if idempotency_key:
                    raced = self.db.scalar(
                        select(JobExecution).where(JobExecution.idempotency_key == idempotency_key)
                    )
                    if raced is not None:
                        return JobResult(execution=raced, skipped=True)
                raise

        attempt_started = utcnow()
        timeout = timeout_seconds or self.settings.job_timeout_seconds
        with log_context(job_id=execution.id, job_name=job_name, provider=provider, component="jobs"):
            try:
                if inspect.iscoroutinefunction(handler):
                    result = await asyncio.wait_for(handler(), timeout=timeout)
                else:
                    # Invoke sync handlers off-loop. A sync wrapper may return
                    # an awaitable, which is then awaited under the same bound.
                    result = await asyncio.wait_for(asyncio.to_thread(handler), timeout=timeout)
                    if inspect.isawaitable(result):
                        result = await asyncio.wait_for(result, timeout=timeout)
                processed, rejected = extract_counts(result)
                execution.status = "success"
                execution.finished_at = utcnow()
                execution.duration_ms = int((execution.finished_at - attempt_started).total_seconds() * 1000)
                execution.records_processed = processed
                execution.records_rejected = rejected
                execution.stats = result if isinstance(result, dict) else {}
                execution.error = None
                execution.next_retry_at = None
                self.db.commit()
                log_event(
                    logger, 20, "Job completed", status="success",
                    duration_ms=execution.duration_ms, records_processed=processed, records_rejected=rejected,
                )
                if record_audit_entry:
                    record_audit(
                        self.db, actor="scheduler", action="job.success",
                        entity_type="job_execution", entity_id=execution.id,
                        detail={"job_name": job_name, "provider": provider, "duration_ms": execution.duration_ms,
                                "records_processed": processed, "records_rejected": rejected},
                        outcome="SUCCESS",
                    )
                    self.db.commit()
                return JobResult(execution=execution, outcome=result)
            except asyncio.TimeoutError:
                error = f"Job timed out after {timeout}s"
                permanent = False
                timed_out = True
            except PERMANENT_ERRORS as exc:
                error = f"Permanent failure: {type(exc).__name__}: {exc}"
                permanent = True
                timed_out = False
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                permanent = False
                timed_out = False

            error = str(sanitize_log_text(error))[:2000]
            execution.error = error
            execution.finished_at = utcnow()
            execution.duration_ms = int((execution.finished_at - attempt_started).total_seconds() * 1000)
            retry_attempt = execution.retry_count + 1
            should_retry = (not permanent) and retry_attempt <= execution.max_retries

            if should_retry:
                execution.status = "retry_scheduled"
                execution.retry_count = retry_attempt
                execution.next_retry_at = utcnow() + timedelta(seconds=retry_delay(retry_attempt, self.settings))
                log_event(
                    logger, 30, "Job failed; retry scheduled", status="retry_scheduled",
                    duration_ms=execution.duration_ms, retry_count=retry_attempt,
                    next_retry_at=execution.next_retry_at.isoformat(), error=error,
                )
                action, outcome = "job.retry_scheduled", "FAILURE"
            else:
                execution.status = "timeout" if timed_out else "failed"
                execution.next_retry_at = None
                log_event(
                    logger, 40, "Job failed permanently" if permanent else "Job failed after retries",
                    status=execution.status, duration_ms=execution.duration_ms,
                    retry_count=execution.retry_count, permanent=permanent, error=error,
                )
                action, outcome = "job.failure", "FAILURE"

            self.db.commit()
            if record_audit_entry:
                record_audit(
                    self.db, actor="scheduler", action=action,
                    entity_type="job_execution", entity_id=execution.id,
                    detail={"job_name": job_name, "provider": provider, "error": error,
                            "retry_count": execution.retry_count, "permanent": permanent,
                            "timed_out": timed_out},
                    outcome=outcome,
                )
                self.db.commit()
            return JobResult(execution=execution, outcome=None)

    def recover_stale_jobs(self) -> int:
        """Recover executions stranded in 'running' after a process crash/restart."""
        now = utcnow()
        cutoff = now - timedelta(seconds=self.settings.job_stale_after_seconds)
        stale = self.db.scalars(
            select(JobExecution).where(
                JobExecution.status == "running", JobExecution.started_at < cutoff
            )
        ).all()
        for row in stale:
            row.status = "timeout"
            row.finished_at = now
            row.error = "Stale running execution recovered after process restart"
            log_event(
                logger, 30, "Recovered stale job execution", component="jobs",
                job_id=row.id, job_name=row.job_name, provider=row.provider, status="timeout",
            )
        if stale:
            self.db.commit()
        return len(stale)

    def due_retries(self, limit: int = 20) -> list[JobExecution]:
        now = utcnow()
        return list(self.db.scalars(
            select(JobExecution)
            .where(JobExecution.status == "retry_scheduled", JobExecution.next_retry_at <= now)
            .order_by(JobExecution.next_retry_at)
            .limit(limit)
        ).all())


def build_alerts(db: Session, settings: Settings, *, database_ok: bool = True, migration_ok: bool = True) -> list[dict]:
    """Evaluate deterministic thresholds and return alert definitions (no DB writes)."""
    now = utcnow()
    alerts: list[dict] = []

    def add(code: str, severity: str, source: str, title: str, message: str, resource_id: str | None = None,
            details: dict | None = None) -> None:
        alerts.append(dict(
            dedup_key=f"{code}:{resource_id or 'global'}", code=code, severity=severity,
            status="active", source=source, resource_id=resource_id,
            title=str(sanitize_log_text(title))[:255],
            message=str(sanitize_log_text(message))[:2000],
            details=sanitize_log_text(details or {}),
            first_seen_at=now, last_seen_at=now,
        ))

    if not database_ok:
        add("DATABASE_DOWN", "critical", "database", "Database connection failed",
            "Primary database is unreachable; ingestion and authentication are unavailable.")
    if not migration_ok:
        add("MIGRATION_FAILED", "critical", "migration", "Database migrations missing or failed",
            "Required schema/alembic_version is missing; refusing to serve production traffic.")

    # Repeated provider ingestion failures and rate limiting.
    since_30m = now - timedelta(minutes=30)
    since_1h = now - timedelta(hours=1)
    for source in db.scalars(select(Source).where(Source.enabled.is_(True))).all():
        if (source.consecutive_failures or 0) >= settings.alert_repeated_failures:
            add("REPEATED_INGESTION_FAILURES", "warning", "ingestion",
                f"Repeated failures: {source.name}",
                f"{source.consecutive_failures} consecutive failures for {source.key}.",
                resource_id=source.id,
                details={"consecutive_failures": source.consecutive_failures,
                         "last_outcome": source.last_outcome, "backoff_until": str(source.backoff_until)})
        rate_runs = db.scalar(
            select(func.count()).select_from(SourceRun).where(
                SourceRun.source_id == source.id, SourceRun.started_at >= since_1h,
                (SourceRun.rate_limited.is_(True)) | (SourceRun.outcome == "RATE_LIMITED")
            )
        ) or 0
        if rate_runs >= settings.alert_rate_limits:
            add("PROVIDER_RATE_LIMITED", "warning", "provider",
                f"Rate limiting: {source.name}",
                f"{rate_runs} rate-limited runs in the last hour for {source.key}.",
                resource_id=source.id, details={"rate_limited_1h": rate_runs})

    # Scheduler / job failures.
    failed_jobs = db.scalar(
        select(func.count()).select_from(JobExecution).where(
            JobExecution.started_at >= since_1h,
            JobExecution.status.in_(("failed", "timeout")),
        )
    ) or 0
    if failed_jobs >= settings.alert_failed_jobs:
        add("EXCESSIVE_FAILED_JOBS", "warning", "scheduler", "Excessive failed background jobs",
            f"{failed_jobs} failed job executions in the last hour.", details={"failed_1h": failed_jobs})

    retry_due = db.scalar(
        select(func.count()).select_from(JobExecution).where(
            JobExecution.status == "retry_scheduled", JobExecution.next_retry_at <= now
        )
    ) or 0
    if retry_due > 0:
        add("JOB_RETRIES_PENDING", "warning", "scheduler", "Pending job retries",
            f"{retry_due} job retries are due.", details={"due_retries": retry_due})

    lease = db.get(SchedulerLease, "singleton")
    if lease is not None and _aware(lease.lease_expires_at) and _aware(lease.lease_expires_at) < now:
        add("SCHEDULER_LEASE_EXPIRED", "critical", "scheduler", "Scheduler lease expired",
            "No active scheduler holds a valid lease; scheduled work may be stopped.",
            details={"owner_host": lease.owner_host})

    # Expired Colab worker leases and excessive failed jobs.
    expired_leases = db.scalar(
        select(func.count()).select_from(MLJob).where(
            (
                MLJob.status.in_(("CLAIMED", "RUNNING"))
                & MLJob.lease_expires_at.is_not(None)
                & (MLJob.lease_expires_at < now)
            )
            | (
                MLJob.error.like("worker lease expired%")
                & (MLJob.updated_at >= now - timedelta(hours=1))
            )
        )
    ) or 0
    if expired_leases >= settings.alert_expired_leases:
        add("EXPIRED_WORKER_LEASES", "warning", "worker", "Expired worker job leases",
            f"{expired_leases} Colab job lease(s) expired without completion.",
            details={"expired_leases": expired_leases})

    stuck_jobs = db.scalar(
        select(func.count()).select_from(MLJob).where(MLJob.status == "FAILED", MLJob.completed_at >= since_1h)
    ) or 0
    if stuck_jobs >= settings.alert_failed_jobs:
        add("EXCESSIVE_FAILED_ML_JOBS", "warning", "worker", "Excessive failed Colab jobs",
            f"{stuck_jobs} Colab job(s) failed in the last hour.", details={"failed_ml_jobs_1h": stuck_jobs})

    # Stale market data.
    cutoff = now - timedelta(hours=settings.alert_stale_data_hours)
    latest_bar = db.scalar(select(func.max(PriceBar.timestamp)))
    latest_bar_aware = _aware(latest_bar)
    if latest_bar_aware is None or latest_bar_aware < cutoff:
        add("STALE_MARKET_DATA", "warning", "market_data", "Market price data is stale",
            f"No price bar newer than {settings.alert_stale_data_hours}h is stored.",
            details={"latest_bar_at": latest_bar_aware.isoformat() if latest_bar_aware else None})
    stale_sources = db.scalars(
        select(Source).where(
            Source.enabled.is_(True),
            Source.last_success_at.is_not(None),
            Source.last_success_at < cutoff,
        ).limit(10)
    ).all()
    for source in stale_sources:
        add("STALE_SOURCE", "warning", "market_data", f"Stale source: {source.name}",
            f"No successful ingestion for {source.key} in {settings.alert_stale_data_hours}h.",
            resource_id=source.id, details={"last_success_at": str(source.last_success_at)})

    return alerts


class AlertService:
    def __init__(self, db: Session, settings: Settings):
        self.db = db
        self.settings = settings

    def refresh(self, *, database_ok: bool = True, migration_ok: bool = True) -> list[OperationalAlert]:
        definitions = build_alerts(self.db, self.settings, database_ok=database_ok, migration_ok=migration_ok)
        active_keys: set[str] = set()
        now = utcnow()
        for definition in definitions:
            active_keys.add(definition["dedup_key"])
            row = self.db.scalar(
                select(OperationalAlert).where(OperationalAlert.dedup_key == definition["dedup_key"])
            )
            if row is None:
                row = OperationalAlert(**definition, delivered_externally=False)
                self.db.add(row)
                log_event(logger, 30, "Alert raised", component="alerts",
                          status="active", code=definition["code"], severity=definition["severity"])
            else:
                row.occurrence_count += 1
                row.last_seen_at = now
                row.status = "active"
                row.resolved_at = None
                row.message = definition["message"]
                row.details = definition["details"]
        # Auto-resolve alerts whose condition no longer holds.
        existing = self.db.scalars(
            select(OperationalAlert).where(OperationalAlert.status == "active")
        ).all()
        for row in existing:
            if row.dedup_key not in active_keys:
                row.status = "resolved"
                row.resolved_at = now
                log_event(logger, 20, "Alert resolved", component="alerts",
                          status="resolved", code=row.code)
        self.db.commit()
        self.dispatch_external()
        return self.active_alerts()

    def active_alerts(self, limit: int = 50) -> list[OperationalAlert]:
        return list(self.db.scalars(
            select(OperationalAlert).where(OperationalAlert.status == "active")
            .order_by(OperationalAlert.last_seen_at.desc()).limit(limit)
        ).all())

    def resolve(self, alert_id: str) -> bool:
        row = self.db.get(OperationalAlert, alert_id)
        if row is None or row.status == "resolved":
            return False
        row.status = "resolved"
        row.resolved_at = utcnow()
        self.db.commit()
        log_event(logger, 20, "Alert acknowledged", component="alerts",
                  status="resolved", code=row.code)
        return True

    def dispatch_external(self) -> int:
        """Optional webhook delivery; disabled by default (never sends without credentials)."""
        if not self.settings.alert_webhook_enabled or not self.settings.alert_webhook_url:
            return 0
        pending = self.db.scalars(
            select(OperationalAlert).where(
                OperationalAlert.status == "active", OperationalAlert.delivered_externally.is_(False)
            ).limit(20)
        ).all()
        if not pending:
            return 0
        import httpx

        sent = 0
        for row in pending:
            payload = sanitize_log_text({
                "code": row.code, "severity": row.severity, "title": row.title,
                "message": row.message, "source": row.source,
                "last_seen_at": row.last_seen_at.isoformat(),
            })
            try:
                response = httpx.post(
                    self.settings.alert_webhook_url, json=payload,
                    timeout=self.settings.alert_webhook_timeout_seconds,
                )
                if 200 <= response.status_code < 300:
                    row.delivered_externally = True
                    sent += 1
                else:
                    log_event(logger, 30, "Alert webhook rejected", component="alerts",
                              status="failure", code=row.code, http_status=response.status_code)
            except Exception as exc:
                log_event(logger, 30, "Alert webhook failed", component="alerts",
                          status="failure", code=row.code, error=str(sanitize_log_text(exc)))
        self.db.commit()
        return sent
