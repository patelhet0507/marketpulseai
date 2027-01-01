"""Offline operational reliability, health, logging, lease and alert tests."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from app.core.logging import (
    JsonFormatter,
    SanitizingFilter,
    TextFormatter,
    log_context,
    sanitize_log_text,
)
from app.core.rbac import Permission
from app.db.base import new_uuid, utcnow
from app.models.ai import MLJob
from app.models.market import PriceBar
from app.models.operations import JobExecution, SchedulerLease
from app.models.sources import Source, SourceRun
from app.schemas.operations import ComponentHealth
from app.schemas.ml import MLJobHeartbeat
from app.services.colab import ColabService
from app.services.health import build_operations_health, check_database, check_migrations, compute_health_state
from app.services.reliability import AlertService, JobReliabilityService, PermanentJobError, build_alerts, retry_delay


# -- Structured logging -------------------------------------------------------


def test_logging_sanitises_secrets_and_personal_data():
    secret_text = (
        "login password=Str0ng-Passphrase!2026 Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc.def "
        "X-API-Key: mpk_abcdefghijklmnop1234 Cookie: mp_refresh=eyJabc.def.ghi "
        "contact alice@private-bank.example"
    )
    cleaned = str(sanitize_log_text(secret_text))
    assert "Str0ng-Passphrase!2026" not in cleaned
    assert "mpk_abcdefghijklmnop1234" not in cleaned
    assert "alice@private-bank.example" not in cleaned
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert cleaned.count("[REDACTED]") >= 4

    structured = sanitize_log_text({"api_key": "mpk_1234567890", "nested": {"password": "secret123"}, "safe": "ok"})
    assert structured["api_key"] == "[REDACTED]"
    assert structured["nested"]["password"] == "[REDACTED]"
    assert structured["safe"] == "ok"

    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, secret_text, (), None)
    record.extra_fields = {"email": "alice@private-bank.example", "safe": "ok"}
    assert SanitizingFilter().filter(record) is True
    assert "[REDACTED]" in record.getMessage()
    assert "Str0ng-Passphrase!2026" not in record.getMessage()
    assert record.extra_fields["email"] == "[REDACTED]"
    assert record.extra_fields["safe"] == "ok"

    with log_context(request_id="req-1", job_id="job-1", job_name="collect_news", provider="gdelt", status="success", duration_ms=42):
        payload = json.loads(JsonFormatter().format(record))
        assert payload["timestamp"].endswith("+00:00")
        assert payload["level"] == "ERROR"
        assert payload["request_id"] == "req-1"
        assert payload["job_id"] == "job-1"
        assert payload["job_name"] == "collect_news"
        assert payload["provider"] == "gdelt"
        assert payload["duration_ms"] == 42
        assert payload["status"] == "success"
        assert "Str0ng-Passphrase!2026" not in json.dumps(payload)
        text_line = TextFormatter().format(record)
        assert "request_id=req-1" in text_line and "job_id=job-1" in text_line


# -- Health state -------------------------------------------------------------


def test_health_state_calculation():
    assert compute_health_state({"api": "HEALTHY", "database": "HEALTHY"}) == "HEALTHY"
    assert compute_health_state({"api": "HEALTHY", "workers": "DEGRADED"}) == "DEGRADED"
    assert compute_health_state({"api": "DEGRADED", "database": "UNHEALTHY"}) == "UNHEALTHY"
    assert compute_health_state({"api": ComponentHealth(name="api", state="DEGRADED", detail="", checked_at=utcnow())}) == "DEGRADED"
    with pytest.raises(ValueError):
        compute_health_state({"api": "MAYBE"})


def test_component_and_aggregated_health_endpoints(client, db):
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    head = ScriptDirectory.from_config(cfg).get_current_head()

    db.execute(text("DROP TABLE IF EXISTS alembic_version"))
    db.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
    db.execute(text("INSERT INTO alembic_version (version_num) VALUES (:rev)"), {"rev": head})
    db.commit()
    for endpoint in ("/api/health/database", "/api/health/migrations", "/api/health/scheduler", "/api/health/providers",
                     "/api/health/workers", "/api/health/market-data", "/api/health/status"):
        resp = client.get(endpoint)
        assert resp.status_code == 200, (endpoint, resp.text)
        assert "state" in resp.json() or "running" in resp.json()

    status = client.get("/api/health/status").json()
    assert status["state"] in {"HEALTHY", "DEGRADED"}
    assert status["components"]["database"]["state"] == "HEALTHY"
    assert status["components"]["scheduler"]["metrics"]["running"] is False
    assert status["worker_availability"]["connected"] is False
    assert "not continuously available" in status["worker_availability"]["availability_note"]
    assert status["data_freshness"]["stale"] is True  # no price bars in fresh test DB

    from app.core.config import get_settings

    comp, revision = check_database(db, get_settings())
    assert comp.state == "HEALTHY"
    assert revision is None  # connectivity checks are separate from schema checks
    migration, revision = check_migrations(db, get_settings())
    assert migration.state == "HEALTHY"
    assert revision == head


# -- Job reliability ----------------------------------------------------------


def test_retry_backoff_exponential():
    from app.core.config import get_settings

    settings = get_settings()
    assert retry_delay(1, settings) == settings.job_retry_base_seconds
    assert retry_delay(2, settings) == settings.job_retry_base_seconds * 2
    assert retry_delay(20, settings) == settings.job_retry_max_seconds


def test_job_transient_retry_permanent_failure_timeout_and_idempotency(db):
    from app.core.config import get_settings

    settings = get_settings().model_copy(update={
        "job_retry_base_seconds": 1, "job_retry_max_seconds": 4, "job_timeout_seconds": 2
    })
    service = JobReliabilityService(db, settings, host_id="test-host")

    attempts: list[int] = []

    async def transient():
        attempts.append(1)
        if len(attempts) == 1:
            raise ConnectionError("temporary upstream timeout")
        return {"records_processed": 7, "records_rejected": 1}

    first = asyncio.run(service.run_job("collect_news", transient, idempotency_key="idem-1", max_retries=2))
    assert first.execution.status == "retry_scheduled"
    assert first.execution.retry_count == 1
    assert first.execution.next_retry_at is not None
    assert "temporary upstream timeout" in first.execution.error

    duplicate = asyncio.run(service.run_job("collect_news", transient, idempotency_key="idem-1", max_retries=2))
    assert duplicate.skipped is True and duplicate.execution.id == first.execution.id

    retried = asyncio.run(service.run_job("collect_news", transient, max_retries=2))
    assert retried.execution.status == "success"
    assert retried.execution.records_processed == 7
    assert retried.execution.records_rejected == 1
    assert retried.execution.duration_ms is not None

    async def permanent():
        raise PermanentJobError("Invalid configuration password=Str0ng-Passphrase!2026")

    failed = asyncio.run(service.run_job("evaluate_outcomes", permanent, max_retries=3))
    assert failed.execution.status == "failed"
    assert failed.execution.retry_count == 0  # never retried
    assert "Str0ng-Passphrase!2026" not in failed.execution.error
    assert "[REDACTED]" in failed.execution.error

    async def slow():
        await asyncio.sleep(3)

    timed_out = asyncio.run(service.run_job("refresh_prices", slow, max_retries=0, timeout_seconds=1))
    assert timed_out.execution.status == "timeout"
    assert "timed out" in timed_out.execution.error

    # Failure recorded in job_executions and audit.
    rows = db.scalars(select(JobExecution)).all()
    assert {r.status for r in rows} >= {"retry_scheduled", "success", "failed"}


def test_duplicate_running_job_protection_and_stale_recovery(db):
    from app.core.config import get_settings
    from app.services.audit import record_audit

    settings = get_settings().model_copy(update={"job_stale_after_seconds": 30})
    service = JobReliabilityService(db, settings, host_id="test-host")

    async def slow_job():
        await asyncio.sleep(0.2)
        return {"records_processed": 1}

    first = asyncio.run(service.run_job("collect_news", slow_job))
    # Simulate a concurrent duplicate by inserting an active running row directly.
    db.add(JobExecution(
        id=new_uuid(), job_name="collect_news", job_type="scheduled",
        started_at=utcnow(), status="running", retry_count=0, max_retries=3,
        records_processed=0, records_rejected=0,
    ))
    db.commit()
    duplicate = asyncio.run(service.run_job("collect_news", slow_job))
    assert duplicate.skipped is True

    # Age running rows and verify crash recovery.
    old = utcnow() - timedelta(minutes=10)
    for row in db.scalars(select(JobExecution).where(JobExecution.status == "running")):
        row.started_at = old
    db.commit()
    assert service.recover_stale_jobs() >= 1
    assert all(r.status != "running" for r in db.scalars(select(JobExecution)).all())
    assert record_audit is not None


def test_due_retry_reuses_execution_and_preserves_retry_count(db):
    from app.core.config import get_settings

    settings = get_settings().model_copy(update={"job_retry_base_seconds": 1})
    row = JobExecution(
        id=new_uuid(), job_name="collect_news", job_id="collect:one", job_type="scheduled",
        idempotency_key="retry-preserved-key", started_at=utcnow() - timedelta(minutes=2),
        status="running", retry_count=1, max_retries=3, records_processed=0, records_rejected=0,
    )
    db.add(row)
    db.commit()

    async def transient():
        raise ConnectionError("still unavailable")

    result = asyncio.run(JobReliabilityService(db, settings).run_job(
        row.job_name, transient, retry_execution_id=row.id,
    ))
    assert result.execution.id == row.id
    assert result.execution.job_id == "collect:one"
    assert result.execution.idempotency_key == "retry-preserved-key"
    assert result.execution.retry_count == 2
    assert result.execution.status == "retry_scheduled"


def test_due_retries_query(db):
    from app.core.config import get_settings

    settings = get_settings()
    service = JobReliabilityService(db, settings)
    db.add(JobExecution(
        id=new_uuid(), job_name="collect_news", job_type="scheduled",
        started_at=utcnow() - timedelta(minutes=2), status="retry_scheduled",
        retry_count=1, max_retries=3, next_retry_at=utcnow() - timedelta(seconds=1),
        records_processed=0, records_rejected=0,
    ))
    db.add(JobExecution(
        id=new_uuid(), job_name="collect_news", job_type="scheduled",
        started_at=utcnow(), status="retry_scheduled",
        retry_count=1, max_retries=3, next_retry_at=utcnow() + timedelta(minutes=5),
        records_processed=0, records_rejected=0,
    ))
    db.commit()
    assert len(service.due_retries()) == 1


# -- Scheduler duplicate protection ------------------------------------------


def test_scheduler_singleton_lease_and_status(db):
    from app.core.config import get_settings
    from app.workers import scheduler as sched

    settings = get_settings().model_copy(update={"scheduler_lease_seconds": 60})
    with __import__("app.db.session", fromlist=["SessionLocal"]).SessionLocal() as session:
        assert sched.acquire_or_renew_lease(session, settings) is True  # first host acquires
        original = sched._host_id
        sched._host_id = "other-host-999"
        try:
            assert sched.acquire_or_renew_lease(session, settings) is False  # duplicate rejected
            row = session.get(SchedulerLease, "singleton")
            row.lease_expires_at = utcnow() - timedelta(seconds=5)
            session.commit()
            assert sched.acquire_or_renew_lease(session, settings) is True  # expired lease takeover
        finally:
            sched._host_id = original
        status = sched.get_scheduler_status(session, settings)
        assert status["lease_valid"] is True
        assert status["timezone"] == "UTC"
        assert "collect_news" in [j["name"] for j in status["jobs"]]
        assert all(j["max_instances"] == 1 and j["misfire_grace_seconds"] == 300 for j in status["jobs"])


# -- Colab worker availability and leases ------------------------------------


def test_worker_heartbeat_lease_expiry_and_monitoring(db):
    from app.core.config import get_settings

    settings = get_settings()
    service = ColabService(db, settings)
    job = MLJob(kind="inference", status="PENDING", payload={"connectivity_test": True})
    db.add(job)
    db.commit()

    claimed = service.claim_next(
        __import__("app.schemas.ml", fromlist=["MLJobClaimRequest"]).MLJobClaimRequest(
            worker_id="worker-alpha", lease_seconds=60
        )
    )
    assert claimed is not None
    worker = service.heartbeat(MLJobHeartbeat(worker_id="worker-alpha", current_job_id=job.id, extend_lease_seconds=60))
    assert worker.is_online is True

    status = service.status()
    assert status.connected is True
    assert status.online_workers == 1
    assert status.expired_leases == 0

    # Expire lease and simulate stale heartbeat.
    row = db.get(MLJob, job.id)
    row.lease_expires_at = utcnow() - timedelta(seconds=10)
    worker_row = db.scalar(select(__import__("app.models.ai", fromlist=["MLWorker"]).MLWorker).where(
        __import__("app.models.ai", fromlist=["MLWorker"]).MLWorker.worker_id == "worker-alpha"
    ))
    worker_row.last_seen_at = utcnow() - timedelta(hours=1)
    db.commit()

    status = service.status()
    assert status.connected is False  # stale heartbeat never reported online
    assert status.online_workers == 0
    assert status.expired_leases == 1
    assert status.workers[0].lease_expired is True

    assert service._expire_leases() == 1
    db.commit()
    assert db.get(MLJob, job.id).status == "PENDING"
    alerts = [a["code"] for a in build_alerts(db, settings)]
    assert "EXPIRED_WORKER_LEASES" in alerts  # requeued/failed lease expiry remains observable

    capped = MLJob(
        kind="inference", status="RUNNING", payload={}, claimed_by="worker-beta",
        attempts=1, lease_expires_at=utcnow() - timedelta(seconds=1),
    )
    db.add(capped)
    db.commit()
    limited_service = ColabService(db, settings.model_copy(update={"colab_max_attempts": 1}))
    assert limited_service._expire_leases() == 1
    db.commit()
    assert db.get(MLJob, capped.id).status == "FAILED"
    assert db.get(MLJob, capped.id).completed_at is not None


# -- Alert thresholds ---------------------------------------------------------


def test_alert_thresholds_refresh_and_resolution(seeded_db):
    from app.core.config import get_settings
    from app.models.user import AuditLog

    settings = get_settings().model_copy(update={
        "alert_repeated_failures": 2, "alert_rate_limits": 1, "alert_failed_jobs": 2,
        "alert_stale_data_hours": 48,
    })
    db = seeded_db
    source = db.scalar(select(Source))
    source.enabled = True
    source.consecutive_failures = 3
    source.last_outcome = "FAILED"
    db.add(SourceRun(
        source_id=source.id, started_at=utcnow(), status="failed", outcome="RATE_LIMITED",
        rate_limited=True, documents_found=0, documents_ingested=0, duplicates=0,
        invalid=0, errors=1, records_received=0, records_accepted=0, records_rejected=0,
    ))
    for name in ("collect_news", "evaluate_outcomes"):
        db.add(JobExecution(
            id=new_uuid(), job_name=name, job_type="scheduled",
            started_at=utcnow(), status="failed", retry_count=0, max_retries=3,
            records_processed=0, records_rejected=0, error="temporary failure",
        ))
    db.commit()

    async def broken():
        raise RuntimeError("upstream broke with token=mpk_secretvalue12345")

    asyncio.run(JobReliabilityService(db, settings).run_job("broken_job", broken, max_retries=0))

    codes = {a["code"] for a in build_alerts(db, settings, database_ok=False, migration_ok=False)}
    assert {"DATABASE_DOWN", "MIGRATION_FAILED", "REPEATED_INGESTION_FAILURES",
            "PROVIDER_RATE_LIMITED", "EXCESSIVE_FAILED_JOBS", "STALE_MARKET_DATA"} <= codes

    alert_service = AlertService(db, settings)
    active = alert_service.refresh(database_ok=False, migration_ok=False)
    assert len(active) >= 5
    first = active[0]
    assert alert_service.refresh(database_ok=False, migration_ok=False)[0].occurrence_count >= 2
    assert alert_service.resolve(first.id) is True
    assert alert_service.dispatch_external() == 0  # webhook disabled by default
    assert db.scalar(select(AuditLog).where(AuditLog.action == "job.failure")) is not None
