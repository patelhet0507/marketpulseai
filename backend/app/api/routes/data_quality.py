"""Market-data quality and auditable price-issue endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select

from app.api.deps import DbSession, PaginationDep, SettingsDep
from app.core.security import AuthContext, require_api_key
from app.db.base import utcnow
from app.models.market import Instrument, PriceDataIssue
from app.schemas.common import Page
from app.schemas.market import (
    IssueResolveRequest,
    InstrumentQualityOut,
    MarketDataQualitySummary,
    PriceDataIssueOut,
)
from app.services.audit import record_audit
from app.services.market_quality import market_quality_summary

router = APIRouter(tags=["data-quality"], dependencies=[Depends(require_api_key)])


@router.get("/data-quality/summary", response_model=MarketDataQualitySummary)
def get_market_quality(db: DbSession, settings: SettingsDep):
    return market_quality_summary(db, settings)


@router.get("/instruments/{instrument_id}/data-quality", response_model=InstrumentQualityOut)
def get_instrument_quality(instrument_id: str, db: DbSession, settings: SettingsDep):
    if db.get(Instrument, instrument_id) is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    summary = market_quality_summary(db, settings)
    match = next((item for item in summary.instruments if item.instrument_id == instrument_id), None)
    if match is None:
        raise HTTPException(status_code=404, detail="Instrument quality not available")
    return match


@router.get("/data-quality/issues", response_model=Page[PriceDataIssueOut])
def list_price_issues(
    db: DbSession,
    pagination: PaginationDep,
    issue_code: str | None = None,
    instrument_id: str | None = None,
    resolved: bool | None = Query(default=False),
    severity: str | None = None,
):
    filters = []
    if issue_code:
        filters.append(PriceDataIssue.issue_code == issue_code)
    if instrument_id:
        filters.append(PriceDataIssue.instrument_id == instrument_id)
    if resolved is not None:
        filters.append(PriceDataIssue.resolved.is_(resolved))
    if severity:
        filters.append(PriceDataIssue.severity == severity)
    total = db.scalar(select(func.count()).select_from(PriceDataIssue).where(*filters)) or 0
    rows = db.scalars(
        select(PriceDataIssue)
        .where(*filters)
        .order_by(PriceDataIssue.created_at.desc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    ).all()
    return Page(
        items=[PriceDataIssueOut.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/data-quality/issues/{issue_id}/resolve", response_model=PriceDataIssueOut)
def resolve_price_issue(
    issue_id: str,
    payload: IssueResolveRequest,
    db: DbSession,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    row = db.get(PriceDataIssue, issue_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Price issue not found")
    if row.resolved:
        raise HTTPException(status_code=409, detail="Issue is already resolved")
    row.resolved = True
    row.resolved_at = utcnow()
    row.resolution_note = payload.note
    record_audit(
        db,
        actor=ctx.kind,
        action="price_issue.resolve",
        entity_type="price_data_issue",
        entity_id=row.id,
        detail={"issue_code": row.issue_code, "note": payload.note},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(row)
    return row
