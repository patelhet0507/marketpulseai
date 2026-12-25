"""Liveness, readiness, component and aggregated operational health endpoints."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from app import __version__
from app.api.deps import DbSession, SettingsDep
from app.core.security import require_api_key
from app.models.ai import Prediction
from app.models.events import NewsEvent
from app.models.market import Instrument
from app.models.sources import Source
from app.schemas.common import HealthStatus
from app.schemas.operations import OperationsHealthOut
from app.services.health import (
    build_operations_health,
    check_database,
    check_migrations,
    check_market_data,
    check_providers,
    check_scheduler,
    check_workers,
)
from app.services.config_validation import build_config_report, build_database_diagnostic
from app.db.session import pool_status

router = APIRouter(tags=["health"])


@router.api_route("/health", methods=["GET", "HEAD"], response_model=HealthStatus)
def health(db: DbSession, settings: SettingsDep):
    """Legacy dashboard health: derived from aggregated component state."""
    ops = build_operations_health(db, settings)
    database = "ok" if ops.components["database"].state == "HEALTHY" else ops.components["database"].detail
    return HealthStatus(
        status="ok" if ops.state == "HEALTHY" else "degraded",
        app=settings.app_name,
        version=__version__,
        environment=settings.environment,
        database=database,
        timestamp=datetime.now(timezone.utc).isoformat(),
        demo_mode=settings.demo_mode,
    )


@router.api_route("/health/live", methods=["GET", "HEAD"])
def health_live():
    """Liveness: process is accepting requests (no dependency checks)."""
    return {"status": "live"}


@router.api_route("/health/ready", methods=["GET", "HEAD"])
def health_ready(db: DbSession, settings: SettingsDep):
    """Readiness: database reachable and Alembic migrations applied."""
    component, _ = check_database(db, settings)
    migrations, revision = check_migrations(db, settings) if component.state == "HEALTHY" else (None, None)
    if component.state != "HEALTHY" or migrations is None or migrations.state != "HEALTHY":
        reason = component.detail if component.state != "HEALTHY" else migrations.detail if migrations else "Migration state unavailable"
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "reason": reason, "revision": revision},
        )
    return {"status": "ready", "revision": revision}


@router.get("/health/stats")
def health_stats(db: DbSession):
    return {
        "sources": db.scalar(select(func.count()).select_from(Source)) or 0,
        "instruments": db.scalar(select(func.count()).select_from(Instrument)) or 0,
        "events": db.scalar(select(func.count()).select_from(NewsEvent)) or 0,
        "predictions": db.scalar(select(func.count()).select_from(Prediction)) or 0,
    }


@router.get("/health/database", dependencies=[Depends(require_api_key)])
def health_database(db: DbSession, settings: SettingsDep):
    component, _ = check_database(db, settings)
    return component.model_dump(mode="json")


@router.get("/health/migrations", dependencies=[Depends(require_api_key)])
def health_migrations(db: DbSession, settings: SettingsDep):
    component, revision = check_migrations(db, settings)
    return {**component.model_dump(mode="json"), "revision": revision}


@router.get("/health/scheduler", dependencies=[Depends(require_api_key)])
def health_scheduler(db: DbSession, settings: SettingsDep):
    return check_scheduler(db, settings).model_dump(mode="json")


@router.get("/health/providers", dependencies=[Depends(require_api_key)])
def health_providers(db: DbSession, settings: SettingsDep):
    component, _ = check_providers(db, settings)
    return component.model_dump(mode="json")


@router.get("/health/workers", dependencies=[Depends(require_api_key)])
def health_workers(db: DbSession, settings: SettingsDep):
    component, _ = check_workers(db, settings)
    return component.model_dump(mode="json")


@router.get("/health/market-data", dependencies=[Depends(require_api_key)])
def health_market_data(db: DbSession, settings: SettingsDep):
    component, _ = check_market_data(db, settings)
    return component.model_dump(mode="json")


@router.get("/health/status", response_model=OperationsHealthOut, dependencies=[Depends(require_api_key)])
def health_status(db: DbSession, settings: SettingsDep):
    """Aggregated operations view backed entirely by live component checks."""
    return build_operations_health(db, settings)

@router.get("/health/config", dependencies=[Depends(require_api_key)])
def health_config(settings: SettingsDep):
    """Configuration readiness report (no secrets)."""
    return build_config_report(settings)


@router.get("/health/database-diagnostic", dependencies=[Depends(require_api_key)])
def health_database_diagnostic(settings: SettingsDep):
    """Sanitized database URL diagnostics (no secrets).

    Reports which DATABASE_URL components are present, the detected
    dialect, whether SSL is configured, and whether a connection test
    succeeds. Never returns passwords, full URLs, or credentials.
    """
    return build_database_diagnostic(settings, test_connection=True)


@router.get("/health/pool", dependencies=[Depends(require_api_key)])
def health_pool():
    """Connection-pool status (no secrets).

    Reports pool size, checked-in/out connections, overflow count, and
    dialect/driver information. Safe to expose via HTTP health endpoints.
    """
    return pool_status()
