"""Health state aggregation from real database, scheduler, provider and worker data."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.schemas.operations import (
    AlertOut,
    ComponentHealth,
    HealthState,
    JobExecutionOut,
    OperationsHealthOut,
)
from app.models.market import PriceBar
from app.models.sources import SourceRun
from app.services.colab import ColabService
from app.services.provider_health import build_connector_health
from app.services.reliability import AlertService
from app.workers.scheduler import get_scheduler_status

HEALTH_STATES: tuple[str, ...] = ("HEALTHY", "DEGRADED", "UNHEALTHY")


def compute_health_state(components: dict[str, str | ComponentHealth]) -> HealthState:
    """Pure state calculation: any UNHEALTHY wins, then DEGRADED, else HEALTHY."""
    states = [
        comp.state if isinstance(comp, ComponentHealth) else str(comp)
        for comp in components.values()
    ]
    unknown = [s for s in states if s not in HEALTH_STATES]
    if unknown:
        raise ValueError(f"Unknown health state: {unknown[0]}")
    if "UNHEALTHY" in states:
        return "UNHEALTHY"
    if "DEGRADED" in states:
        return "DEGRADED"
    return "HEALTHY"


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def check_database(db: Session, settings: Settings) -> tuple[ComponentHealth, str | None]:
    """Check database connectivity only; migration state is reported separately."""
    checked = datetime.now(timezone.utc)
    try:
        started = datetime.now(timezone.utc)
        db.execute(text("SELECT 1"))
        latency_ms = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
        pool = getattr(db.get_bind().pool, "size", lambda: None)()
        return ComponentHealth(
            name="database", state="HEALTHY", detail="Database connection is responding",
            checked_at=checked,
            metrics={"dialect": db.get_bind().dialect.name, "latency_ms": latency_ms, "pool_size": pool},
        ), None
    except Exception as exc:
        return ComponentHealth(
            name="database", state="UNHEALTHY",
            detail=f"Database connection failed: {type(exc).__name__}",
            checked_at=checked, metrics={"error_type": type(exc).__name__},
        ), None


def check_migrations(db: Session, settings: Settings) -> tuple[ComponentHealth, str | None]:
    """Compare the database Alembic revision with this deployment's code head."""
    checked = datetime.now(timezone.utc)
    try:
        if settings.database_url.startswith("sqlite"):
            tables = set(db.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).scalars().all())
        else:
            tables = set(db.execute(text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )).scalars().all())
        required = {"alembic_version", "users", "sources", "job_executions", "operational_alerts"}
        missing = sorted(required - tables)
        current = None
        if "alembic_version" in tables:
            current = db.execute(text("SELECT version_num FROM alembic_version")).scalar()
        alembic_ini = Path(__file__).resolve().parents[2] / "alembic.ini"
        script = ScriptDirectory.from_config(Config(str(alembic_ini)))
        expected = script.get_current_head()
        # During a rolling deploy, migrations may be applied to the database
        # before every code instance is replaced. A database AHEAD of this
        # deployment's head is safe when the intervening migrations are
        # additive (new tables/columns only): the older code cannot lose
        # access to anything it already used. Only a database BEHIND or on
        # a diverged branch is unhealthy.
        ahead = False
        if current and current != expected:
            try:
                script.get_revision(current)
                ahead = expected in {
                    rev.revision for rev in script.walk_revisions(script.get_base(), current)
                }
            except Exception:
                ahead = False
        healthy = not missing and (current == expected or ahead)
        detail = (
            f"Database schema is at migration head {expected}" if current == expected and not missing else
            f"Database schema is ahead of deployment head (current={current}, expected={expected}); "
            "forward migrations are additive" if healthy else
            f"Migration mismatch (current={current or 'none'}, expected={expected or 'none'}, "
            f"missing_tables={','.join(missing) or 'none'})"
        )
        return ComponentHealth(
            name="migrations", state="HEALTHY" if healthy else "UNHEALTHY",
            detail=detail, checked_at=checked,
            metrics={
                "current_revision": current, "expected_revision": expected,
                "missing_tables": missing, "db_ahead_of_code": ahead,
            },
        ), current
    except Exception as exc:
        return ComponentHealth(
            name="migrations", state="UNHEALTHY",
            detail=f"Migration state could not be verified: {type(exc).__name__}",
            checked_at=checked, metrics={"error_type": type(exc).__name__},
        ), None


def check_scheduler(db: Session, settings: Settings) -> ComponentHealth:
    status = get_scheduler_status(db, settings)
    checked = datetime.now(timezone.utc)
    if not settings.scheduler_enabled:
        state, detail = "HEALTHY", "In-process scheduler disabled (optional; external scheduler or manual jobs)"
    elif status["running"] and status["duplicate_protection"]:
        state, detail = "HEALTHY", f"Scheduler running under lease {status['host_id']}"
    elif status["duplicate_rejected"]:
        state, detail = "DEGRADED", "Another scheduler holds the active lease (duplicate protection active)"
    else:
        state, detail = "DEGRADED", "Scheduler enabled but not running or lease expired"
    return ComponentHealth(name="scheduler", state=state, detail=detail, checked_at=checked,
                           metrics={k: v for k, v in status.items() if k != "jobs"})


def check_providers(db: Session, settings: Settings) -> tuple[ComponentHealth, dict[str, Any]]:
    summary = build_connector_health(db, settings)
    checked = datetime.now(timezone.utc)
    enabled = [s for s in summary.sources if s.enabled]
    active = [s for s in enabled if s.availability == "AVAILABLE"]
    problems = [s for s in enabled if s.status in {"failing", "rate_limited", "backoff", "stale", "unconfigured", "degraded"}]
    if not enabled:
        state, detail = "HEALTHY", "No providers are enabled (no ingestion expected)"
    elif problems:
        state, detail = "DEGRADED", f"{len(problems)} of {len(enabled)} enabled providers need attention"
    elif not active:
        state, detail = "DEGRADED", "Enabled providers are not configured or available"
    else:
        state, detail = "HEALTHY", f"{len(active)} configured providers operating normally"
    metrics = {
        "active_connectors": summary.active_connectors,
        "failed_connectors": summary.failed_connectors,
        "rate_limited_connectors": summary.rate_limited_connectors,
        "backoff_connectors": summary.backoff_connectors,
        "last_collection_at": summary.last_collection_at.isoformat() if summary.last_collection_at else None,
        "documents_24h": summary.documents_24h,
        "records_accepted_24h": summary.records_accepted_24h,
        "records_rejected_24h": summary.records_rejected_24h,
        "sources": [
            {
                "source_id": source.source_id,
                "key": source.key,
                "name": source.name,
                "enabled": source.enabled,
                "availability": source.availability,
                "status": source.status,
                "last_success_at": source.last_success_at.isoformat() if source.last_success_at else None,
                "consecutive_failures": source.consecutive_failures,
                "rate_limited_24h": source.rate_limited_24h,
                "records_accepted_24h": source.records_accepted_24h,
                "records_rejected_24h": source.records_rejected_24h,
            }
            for source in summary.sources
        ],
    }
    return ComponentHealth(name="providers", state=state, detail=detail, checked_at=checked, metrics=metrics), metrics


def check_workers(db: Session, settings: Settings) -> tuple[ComponentHealth, dict[str, Any]]:
    colab = ColabService(db, settings).status()
    checked = datetime.now(timezone.utc)
    if colab.expired_leases > 0:
        state, detail = "DEGRADED", f"{colab.expired_leases} expired Colab job lease(s) detected"
    elif colab.pending_jobs > 0 and colab.online_workers == 0:
        state, detail = "DEGRADED", f"{colab.pending_jobs} queued job(s) but no online Colab worker"
    elif colab.online_workers > 0:
        state, detail = "HEALTHY", f"{colab.online_workers} Colab worker(s) sent a recent heartbeat"
    else:
        state, detail = "HEALTHY", "No Colab runtime connected (optional, pull-based execution)"
    metrics = {
        "connected": colab.connected,
        "online_workers": colab.online_workers,
        "total_workers": colab.total_workers,
        "pending_jobs": colab.pending_jobs,
        "running_jobs": colab.running_jobs,
        "completed_jobs": colab.completed_jobs,
        "failed_jobs": colab.failed_jobs,
        "failed_jobs_1h": colab.failed_jobs_1h,
        "expired_leases": colab.expired_leases,
        "completed_experiments": colab.completed_experiments,
        "last_heartbeat": colab.last_heartbeat.isoformat() if colab.last_heartbeat else None,
        "availability_note": colab.availability_note,
    }
    return ComponentHealth(name="workers", state=state, detail=detail, checked_at=checked, metrics=metrics), metrics


def check_market_data(db: Session, settings: Settings) -> tuple[ComponentHealth, dict[str, Any]]:
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=settings.alert_stale_data_hours)
    latest_bar = db.scalar(select(func.max(PriceBar.timestamp)))
    latest = _aware(latest_bar)
    stale = latest is None or latest < cutoff
    freshness_hours = round((now - latest).total_seconds() / 3600, 2) if latest else None
    metrics = {
        "latest_bar_at": latest.isoformat() if latest else None,
        "freshness_hours": freshness_hours,
        "stale_after_hours": settings.alert_stale_data_hours,
        "stale": stale,
    }
    return ComponentHealth(
        name="market_data",
        state="DEGRADED" if stale else "HEALTHY",
        detail="No recent price bars stored" if stale else "Price data within freshness threshold",
        checked_at=now, metrics=metrics,
    ), metrics


def build_operations_health(db: Session, settings: Settings) -> OperationsHealthOut:
    from app.models.operations import JobExecution

    now = datetime.now(timezone.utc)
    database, _ = check_database(db, settings)
    if database.state != "HEALTHY":
        unavailable = ComponentHealth(
            name="dependency", state="DEGRADED",
            detail="Not evaluated because the database is unavailable", checked_at=now,
        )
        components = {
            "api": ComponentHealth(name="api", state="HEALTHY", detail="API process responding", checked_at=now),
            "database": database,
            "migrations": ComponentHealth(name="migrations", state="UNHEALTHY", detail="Cannot verify migrations without database access", checked_at=now),
            "scheduler": ComponentHealth(name="scheduler", state="DEGRADED" if settings.scheduler_enabled else "HEALTHY",
                                          detail="Database-backed scheduler lease cannot be checked", checked_at=now),
            "providers": ComponentHealth(name="providers", state="DEGRADED", detail=unavailable.detail, checked_at=now),
            "workers": ComponentHealth(name="workers", state="DEGRADED", detail=unavailable.detail, checked_at=now),
            "market_data": ComponentHealth(name="market_data", state="DEGRADED", detail=unavailable.detail, checked_at=now),
        }
        return OperationsHealthOut(
            state="UNHEALTHY", timestamp=now, components=components,
            data_freshness={"stale": None},
            note="Database is unavailable; dependent operational checks could not be evaluated. Colab runtimes are pull-based.",
        )
    migrations, _ = check_migrations(db, settings)
    scheduler = check_scheduler(db, settings)
    providers, provider_metrics = check_providers(db, settings)
    workers, worker_metrics = check_workers(db, settings)
    freshness_comp, freshness_metrics = check_market_data(db, settings)
    components = {
        "api": ComponentHealth(name="api", state="HEALTHY", detail="API process responding",
                               checked_at=now),
        "database": database,
        "migrations": migrations,
        "scheduler": scheduler,
        "providers": providers,
        "workers": workers,
        "market_data": freshness_comp,
    }
    active_alerts = AlertService(db, settings).active_alerts()
    state = compute_health_state({k: v.state for k, v in components.items()})
    # Critical in-app alerts (e.g. expired scheduler lease) always degrade overall state.
    if state == "HEALTHY" and any(a.severity == "critical" for a in active_alerts):
        state = "DEGRADED"

    recent = db.scalars(
        select(JobExecution).order_by(JobExecution.started_at.desc()).limit(25)
    ).all()
    failed = db.scalars(
        select(JobExecution).where(JobExecution.status.in_(("failed", "timeout")))
        .order_by(JobExecution.started_at.desc()).limit(15)
    ).all()
    last_ingest = db.scalar(
        select(func.max(SourceRun.finished_at)).where(SourceRun.outcome == "SUCCESS")
    )
    return OperationsHealthOut(
        state=state,
        timestamp=now,
        components=components,
        active_alerts=[AlertOut.model_validate(a) for a in active_alerts],
        recent_jobs=[JobExecutionOut.model_validate(j) for j in recent],
        failed_jobs=[JobExecutionOut.model_validate(j) for j in failed],
        data_freshness=freshness_metrics,
        last_successful_ingestion=_aware(last_ingest),
        provider_summary=provider_metrics,
        worker_availability=worker_metrics,
        scheduler_status=get_scheduler_status(db, settings),
    )
