"""Global intelligence feed and event endpoints."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select

from app.api.deps import DbSession, PaginationDep, SettingsDep
from app.core.security import AuthContext, require_api_key
from app.models.ai import Prediction
from app.models.events import EventEntity, EventRelationship, NewsEvent
from app.models.market import Exchange, Instrument
from app.schemas.common import DataMode
from app.schemas.events import EventClusterDetail, EventClusterOut, EventDetail, EventListResponse
from app.schemas.predictions import PredictionRequest, PredictionRunReport
from app.services.audit import record_audit
from app.services.clustering import cluster_for_event
from app.services.predictions import PredictionService
from app.services.serializers import fetch_prediction_outs, serialize_event_detail, serialize_events

router = APIRouter(prefix="/events", tags=["events"], dependencies=[Depends(require_api_key)])


def _data_mode(events: list[NewsEvent]) -> DataMode:
    if not events:
        return "live"
    synthetic = sum(1 for e in events if e.is_synthetic)
    if synthetic == len(events):
        return "demo"
    return "mixed" if synthetic else "live"


@router.get("", response_model=EventListResponse)
def list_events(
    db: DbSession,
    pagination: PaginationDep,
    q: str | None = None,
    source_id: str | None = None,
    category: str | None = None,
    sentiment: str | None = None,
    country: str | None = None,
    market: str | None = None,
    sector: str | None = None,
    company: str | None = None,
    instrument_id: str | None = None,
    verification_status: str | None = Query(default=None, pattern="^(verified|unverified|demo)$"),
    from_date: date | None = None,
    to_date: date | None = None,
    since_hours: int | None = Query(default=None, ge=1, le=24 * 30),
    has_predictions: bool | None = None,
    synthetic: bool | None = None,
    order: str = Query(default="published_desc", pattern="^(published_desc|first_seen_desc)$"),
):
    query = select(NewsEvent)
    count_query = select(func.count(func.distinct(NewsEvent.id)))
    instrument_filter = bool(market or sector or company or instrument_id or country)
    if instrument_filter:
        for statement_name in ("query", "count_query"):
            statement = query if statement_name == "query" else count_query
            statement = (
                statement.join(EventEntity, EventEntity.event_id == NewsEvent.id)
                .join(Instrument, Instrument.id == EventEntity.instrument_id)
                .join(Exchange, Exchange.id == Instrument.exchange_id)
            )
            if statement_name == "query":
                query = statement
            else:
                count_query = statement
    filters = []
    if q:
        filters.append(NewsEvent.headline.ilike(f"%{q}%"))
    if source_id:
        filters.append(NewsEvent.source_id == source_id)
    if category:
        filters.append(NewsEvent.event_category == category)
    if sentiment:
        filters.append(NewsEvent.sentiment == sentiment)
    if country:
        filters.append(or_(NewsEvent.country == country, Instrument.country == country, Exchange.country == country))
    if market:
        filters.append(Exchange.code == market)
    if sector:
        filters.append(Instrument.sector == sector)
    if company:
        company_pattern = f"%{company.strip()}%"
        filters.append(or_(Instrument.name.ilike(company_pattern), Instrument.ticker.ilike(company_pattern)))
    if instrument_id:
        filters.append(EventEntity.instrument_id == instrument_id)
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="from_date must be on or before to_date")
    if from_date:
        filters.append(NewsEvent.published_at >= datetime.combine(from_date, time.min, tzinfo=timezone.utc))
    if to_date:
        filters.append(NewsEvent.published_at < datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=timezone.utc))
    if since_hours:
        filters.append(NewsEvent.published_at >= datetime.now(timezone.utc) - timedelta(hours=since_hours))
    if synthetic is not None:
        filters.append(NewsEvent.is_synthetic.is_(synthetic))
    if verification_status == "demo":
        filters.append(NewsEvent.is_synthetic.is_(True))
    elif verification_status == "verified":
        verified_events = select(EventEntity.event_id).where(
            EventEntity.review_status.in_(("CONFIRMED", "CORRECTED"))
        )
        filters.extend((NewsEvent.is_synthetic.is_(False), NewsEvent.id.in_(verified_events)))
    elif verification_status == "unverified":
        verified_events = select(EventEntity.event_id).where(
            EventEntity.review_status.in_(("CONFIRMED", "CORRECTED"))
        )
        filters.extend((NewsEvent.is_synthetic.is_(False), ~NewsEvent.id.in_(verified_events)))
    if has_predictions is not None:
        predicted_event_ids = select(Prediction.event_id)
        if has_predictions:
            filters.append(NewsEvent.id.in_(predicted_event_ids))
        else:
            filters.append(~NewsEvent.id.in_(predicted_event_ids))
    if filters:
        query = query.where(*filters)
        count_query = count_query.where(*filters)

    ordering = NewsEvent.first_seen_at.desc() if order == "first_seen_desc" else NewsEvent.published_at.desc()
    total = db.scalar(count_query) or 0
    events = db.scalars(
        query.order_by(ordering).distinct().offset(pagination.offset).limit(pagination.limit)
    ).all()
    return EventListResponse(
        items=serialize_events(db, list(events)),
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
        data_mode=_data_mode(list(events)),
    )


@router.get("/categories")
def event_categories():
    from app.services.taxonomy import CATEGORY_SPECS

    return [{"key": spec.key, "label": spec.label} for spec in CATEGORY_SPECS]


@router.get("/{event_id}", response_model=EventDetail)
def get_event(event_id: str, db: DbSession):
    event = db.get(NewsEvent, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return serialize_event_detail(db, event)


@router.get("/{event_id}/cluster", response_model=EventClusterDetail)
def event_cluster(event_id: str, db: DbSession):
    """Story timeline: every clustered report in publication order.

    Members keep their own source, timestamps and labels; ``relation`` says
    how this event relates to the cluster anchor. Legacy events created
    before clustering return a singleton timeline with ``cluster=None``.
    """
    event = db.get(NewsEvent, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")
    cluster, members = cluster_for_event(db, event)
    return EventClusterDetail(
        cluster=EventClusterOut.model_validate(cluster) if cluster else None,
        relation=event.cluster_relation if cluster else "unclustered_legacy",
        members=serialize_events(db, list(members)),
    )


@router.get("/{event_id}/relationships")
def event_relationships(event_id: str, db: DbSession):
    if db.get(NewsEvent, event_id) is None:
        raise HTTPException(status_code=404, detail="Event not found")
    rows = db.execute(
        select(EventRelationship, EventEntity)
        .join(EventEntity, EventEntity.id == EventRelationship.from_entity_id)
        .where(EventRelationship.event_id == event_id)
    ).all()
    output = []
    for relationship, entity in rows:
        output.append(
            {
                "id": relationship.id,
                "from_entity_id": relationship.from_entity_id,
                "to_entity_id": relationship.to_entity_id,
                "from_instrument_id": entity.instrument_id,
                "relationship_type": relationship.relationship_type,
                "confidence": relationship.confidence,
                "evidence": relationship.evidence,
            }
        )
    return output


@router.post("/{event_id}/predict", response_model=PredictionRunReport)
def predict_event(
    event_id: str,
    payload: PredictionRequest,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    event = db.get(NewsEvent, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")
    service = PredictionService(db, settings)
    result = service.predict_event(
        event,
        horizon_days=payload.horizon_days,
        model_keys=payload.model_keys,
        instrument_ids=payload.instrument_ids,
    )
    record_audit(
        db,
        actor=ctx.kind,
        action="event.predict",
        entity_type="news_event",
        entity_id=event.id,
        detail={
            "created": len(result.created),
            "skipped": result.skipped[:10],
            "errors": result.errors[:10],
        },
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    return PredictionRunReport(
        created=fetch_prediction_outs(db, [p.id for p in result.created]),
        skipped=result.skipped[:25],
        errors=result.errors[:25],
    )
