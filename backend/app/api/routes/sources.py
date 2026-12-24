"""Source registry, connector health and ingestion endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select

from app.api.deps import DbSession, PaginationDep, SettingsDep
from app.connectors.registry import connector_catalog
from app.core.security import AuthContext, require_api_key
from app.db.base import utcnow
from app.models.events import NewsEvent
from app.models.sources import IngestionJob, Source, SourceRun
from app.schemas.common import DataMode
from app.schemas.events import (
    ConnectorHealthSummary,
    IngestRequest,
    IngestResult,
    SourceOut,
    SourceRunOut,
    SourceUpdate,
)
from app.services.audit import record_audit
from app.services.ingestion import IngestionService
from app.services.provider_config import provider_configuration
from app.services.provider_health import build_connector_health
from app.services.reliability import JobReliabilityService

router = APIRouter(prefix="/sources", tags=["sources"], dependencies=[Depends(require_api_key)])
ingestion_router = APIRouter(
    prefix="/ingestion", tags=["ingestion"], dependencies=[Depends(require_api_key)]
)


@router.get("", response_model=list[SourceOut])
def list_sources(
    db: DbSession,
    category: str | None = None,
    enabled: bool | None = None,
    limit: int = Query(default=200, ge=1, le=500),
):
    query = select(Source)
    if category:
        query = query.where(Source.category == category)
    if enabled is not None:
        query = query.where(Source.enabled.is_(enabled))
    return db.scalars(query.order_by(Source.category, Source.name).limit(limit)).all()


@router.get("/catalog")
def source_catalog(settings: SettingsDep):
    return {
        "connectors": connector_catalog(),
        "provider_flags": settings.provider_flags(),
        "configuration": provider_configuration(settings),
        "note": "Flags only indicate configuration presence. Secret values are never returned.",
    }


@router.get("/health", response_model=ConnectorHealthSummary)
def connector_health(db: DbSession, settings: SettingsDep):
    return build_connector_health(db, settings)


@router.patch("/{source_id}", response_model=SourceOut)
def update_source(
    source_id: str,
    payload: SourceUpdate,
    db: DbSession,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    source = db.get(Source, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    changes = payload.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(source, key, value)
    record_audit(
        db,
        actor=ctx.kind,
        action="source.update",
        entity_type="source",
        entity_id=source.id,
        detail={"changed": list(changes)},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(source)
    return source


@router.get("/{source_id}/runs", response_model=list[SourceRunOut])
def source_runs(source_id: str, db: DbSession, pagination: PaginationDep):
    if db.get(Source, source_id) is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return db.scalars(
        select(SourceRun)
        .where(SourceRun.source_id == source_id)
        .order_by(SourceRun.started_at.desc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    ).all()


@router.post("/{source_id}/run", response_model=SourceRunOut)
async def run_source_now(
    source_id: str,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    since_hours: int = Query(default=24, ge=1, le=24 * 14),
    limit: int = Query(default=50, ge=1, le=250),
    force: bool = Query(default=True, description="Ignore polling interval and backoff for a manual run"),
    ctx: AuthContext = Depends(require_api_key),
):
    source = db.get(Source, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    since = datetime.now(timezone.utc) - timedelta(hours=since_hours)
    run = await IngestionService(db, settings).run_source(
        source, since=since, limit=limit, force=force
    )
    record_audit(
        db,
        actor=ctx.kind,
        action="source.run",
        entity_type="source",
        entity_id=source.id,
        detail={"run_id": run.id, "status": run.status, "outcome": run.outcome},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    return run


@ingestion_router.post("/run", response_model=IngestResult)
async def run_ingestion(
    payload: IngestRequest,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    job = await IngestionService(db, settings).run_all(
        source_keys=payload.source_keys,
        since_hours=payload.since_hours,
        max_documents_per_source=payload.max_documents_per_source,
        force=True,
    )
    await JobReliabilityService(db, settings).run_job(
        "manual_ingestion", lambda: job,
        job_id=job.id, job_type="manual", idempotency_key=f"manual-ingest:{job.id}",
        allow_concurrent=True, record_audit_entry=False,
    )
    summaries = (job.stats or {}).get("sources", [])
    run_ids = [s["run_id"] for s in summaries]
    runs = db.scalars(select(SourceRun).where(SourceRun.id.in_(run_ids))).all() if run_ids else []
    created_event_ids = [eid for run in runs for eid in (run.stats or {}).get("created_event_ids", [])]
    events = (
        db.scalars(select(NewsEvent).where(NewsEvent.id.in_(created_event_ids))).all()
        if created_event_ids
        else []
    )
    synthetic = sum(1 for e in events if e.is_synthetic)
    if events and synthetic == len(events):
        data_mode: DataMode = "demo"
    elif synthetic:
        data_mode = "mixed"
    else:
        data_mode = "live"
    record_audit(
        db,
        actor=ctx.kind,
        action="ingestion.run",
        entity_type="ingestion_job",
        entity_id=job.id,
        detail={"sources": len(summaries), "events": len(events)},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    return IngestResult(
        started_at=job.started_at or job.created_at,
        finished_at=job.finished_at or utcnow(),
        runs=[SourceRunOut.model_validate(r) for r in runs],
        documents_ingested=sum(r.documents_ingested for r in runs),
        events_created=len(events),
        errors=[r.error_message for r in runs if r.error_message][:20],
        data_mode=data_mode,
    )


@ingestion_router.get("/jobs")
def ingestion_jobs(db: DbSession, pagination: PaginationDep):
    jobs = db.scalars(
        select(IngestionJob)
        .order_by(IngestionJob.created_at.desc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    ).all()
    return [
        {
            "id": j.id,
            "job_type": j.job_type,
            "status": j.status,
            "scheduled_at": j.scheduled_at,
            "started_at": j.started_at,
            "finished_at": j.finished_at,
            "stats": j.stats,
            "error": j.error,
        }
        for j in jobs
    ]
