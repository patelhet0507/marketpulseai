"""In-app alerts and background job execution visibility."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import DbSession, PaginationDep, SettingsDep
from app.core.rbac import Permission, require_permission
from app.core.security import AuthContext, require_api_key
from app.models.operations import JobExecution, OperationalAlert
from app.schemas.operations import AlertOut, JobExecutionOut
from app.services.health import check_database, check_migrations
from app.services.reliability import AlertService

router = APIRouter(prefix="/alerts", tags=["operations"], dependencies=[Depends(require_api_key)])
jobs_router = APIRouter(prefix="/jobs", tags=["operations"], dependencies=[Depends(require_api_key)])


@router.get("", response_model=list[AlertOut])
def list_alerts(
    db: DbSession, settings: SettingsDep, ctx: AuthContext = Depends(require_api_key),
    include_resolved: bool = False, limit: int = Query(default=50, ge=1, le=200),
):
    require_permission(ctx, Permission.AUDIT_READ)
    query = select(OperationalAlert).order_by(OperationalAlert.last_seen_at.desc())
    if not include_resolved:
        query = query.where(OperationalAlert.status == "active")
    rows = db.scalars(query.limit(limit)).all()
    return [AlertOut.model_validate(row) for row in rows]


@router.post("/refresh", response_model=list[AlertOut])
def refresh_alerts(db: DbSession, settings: SettingsDep, ctx: AuthContext = Depends(require_api_key)):
    require_permission(ctx, Permission.AUDIT_READ)
    db_component, _ = check_database(db, settings)
    if db_component.state != "HEALTHY":
        raise HTTPException(status_code=503, detail="Cannot persist alerts while the database is unavailable")
    migration_component, _ = check_migrations(db, settings)
    rows = AlertService(db, settings).refresh(
        database_ok=db_component.state == "HEALTHY",
        migration_ok=bool(migration_component and migration_component.state == "HEALTHY"),
    )
    return [AlertOut.model_validate(row) for row in rows]


@router.post("/{alert_id}/resolve")
def resolve_alert(alert_id: str, db: DbSession, settings: SettingsDep,
                  ctx: AuthContext = Depends(require_api_key)):
    require_permission(ctx, Permission.AUDIT_READ)
    if not AlertService(db, settings).resolve(alert_id):
        raise HTTPException(status_code=404, detail="Active alert not found")
    return {"resolved": True}


@jobs_router.get("/executions", response_model=list[JobExecutionOut])
def list_job_executions(
    db: DbSession, pagination: PaginationDep, ctx: AuthContext = Depends(require_api_key),
    job_name: str | None = None, status: str | None = None,
):
    require_permission(ctx, Permission.AUDIT_READ)
    query = select(JobExecution).order_by(JobExecution.started_at.desc())
    if job_name:
        query = query.where(JobExecution.job_name == job_name)
    if status:
        query = query.where(JobExecution.status == status)
    rows = db.scalars(query.offset(pagination.offset).limit(pagination.limit)).all()
    return [JobExecutionOut.model_validate(row) for row in rows]
