"""API serialization helpers (batched to avoid N+1 queries on feeds)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.ai import ModelRegistry, Prediction, PredictionOutcome
from app.models.events import EventCluster, EventEntity, EventEntityMention, NewsEvent
from app.models.market import Exchange, Instrument
from app.models.sources import Source
from app.schemas.events import (
    EventClusterOut,
    EventDetail,
    EventEntityMentionOut,
    EventEntityOut,
    EventOut,
)
from app.schemas.predictions import PredictionOut
from app.services.predictions import prediction_to_out


def _entity_map(db: Session, event_ids: list[str]) -> dict[str, list[EventEntityOut]]:
    if not event_ids:
        return {}
    rows = db.execute(
        select(EventEntity, Instrument, Exchange)
        .join(Instrument, Instrument.id == EventEntity.instrument_id)
        .join(Exchange, Exchange.id == Instrument.exchange_id)
        .where(EventEntity.event_id.in_(event_ids))
        .order_by(EventEntity.relevance.desc())
    ).all()
    result: dict[str, list[EventEntityOut]] = {}
    for entity, instrument, exchange in rows:
        result.setdefault(entity.event_id, []).append(
            EventEntityOut(
                id=entity.id,
                instrument_id=entity.instrument_id,
                role=entity.role,
                relevance=entity.relevance,
                sentiment=entity.sentiment,
                confidence=entity.confidence,
                mapping_class=entity.mapping_class,
                evidence=entity.evidence or {},
                review_status=entity.review_status,
                ticker=instrument.ticker,
                company_name=instrument.name,
                exchange=exchange.code,
            )
        )
    return result


def _prediction_stats(db: Session, event_ids: list[str]) -> dict[str, tuple[int, str | None]]:
    if not event_ids:
        return {}
    counts = dict(
        db.execute(
            select(Prediction.event_id, func.count())
            .where(Prediction.event_id.in_(event_ids))
            .group_by(Prediction.event_id)
        ).all()
    )
    evaluated = set(
        db.scalars(
            select(Prediction.event_id)
            .join(PredictionOutcome, PredictionOutcome.prediction_id == Prediction.id)
            .where(Prediction.event_id.in_(event_ids))
            .distinct()
        ).all()
    )
    return {
        event_id: (
            counts.get(event_id, 0),
            "evaluated" if event_id in evaluated else ("pending" if counts.get(event_id) else None),
        )
        for event_id in event_ids
    }


def serialize_events(db: Session, events: list[NewsEvent]) -> list[EventOut]:
    if not events:
        return []
    event_ids = [e.id for e in events]
    source_ids = {e.source_id for e in events}
    sources = {
        s.id: s for s in db.scalars(select(Source).where(Source.id.in_(source_ids))).all()
    }
    entities = _entity_map(db, event_ids)
    stats = _prediction_stats(db, event_ids)
    output: list[EventOut] = []
    for event in events:
        count, evaluation = stats.get(event.id, (0, None))
        output.append(
            EventOut(
                id=event.id,
                headline=event.headline,
                summary=event.summary,
                url=event.url,
                source_id=event.source_id,
                source_name=sources[event.source_id].name if event.source_id in sources else None,
                published_at=event.published_at,
                first_seen_at=event.first_seen_at,
                event_category=event.event_category,
                country=event.country,
                industries=event.industries or [],
                sentiment=event.sentiment,
                novelty_score=event.novelty_score,
                evidence_quality=event.evidence_quality,
                status=event.status,
                verification_status=(
                    "demo" if event.is_synthetic else
                    "verified" if any(
                        entity.review_status in {"CONFIRMED", "CORRECTED"}
                        for entity in entities.get(event.id, [])
                    ) else "unverified"
                ),
                is_synthetic=event.is_synthetic,
                cluster_id=event.cluster_id,
                cluster_relation=event.cluster_relation,
                entities=entities.get(event.id, []),
                prediction_count=count,
                evaluation_status=evaluation,
                meta={
                    k: v
                    for k, v in (event.meta or {}).items()
                    if k in {"sentiment_score", "impact_prior", "matched_keywords", "cluster_similarity"}
                },
            )
        )
    return output


def fetch_prediction_outs(
    db: Session,
    prediction_ids: list[str] | None = None,
    *,
    event_id: str | None = None,
    instrument_id: str | None = None,
    model_id: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[PredictionOut]:
    query = (
        select(Prediction, ModelRegistry, Instrument, Exchange, PredictionOutcome, NewsEvent)
        .join(ModelRegistry, ModelRegistry.id == Prediction.model_id)
        .join(Instrument, Instrument.id == Prediction.instrument_id)
        .join(Exchange, Exchange.id == Instrument.exchange_id)
        .join(NewsEvent, NewsEvent.id == Prediction.event_id)
        .outerjoin(PredictionOutcome, PredictionOutcome.prediction_id == Prediction.id)
        .order_by(Prediction.predicted_at.desc())
    )
    if prediction_ids is not None:
        if not prediction_ids:
            return []
        query = query.where(Prediction.id.in_(prediction_ids))
    if event_id is not None:
        query = query.where(Prediction.event_id == event_id)
    if instrument_id is not None:
        query = query.where(Prediction.instrument_id == instrument_id)
    if model_id is not None:
        query = query.where(Prediction.model_id == model_id)
    if status is not None:
        query = query.where(Prediction.status == status)
    rows = db.execute(query.limit(limit)).all()
    return [
        prediction_to_out(
            prediction,
            model=model,
            instrument=instrument,
            exchange=exchange,
            event=event,
            outcome=outcome,
        )
        for prediction, model, instrument, exchange, outcome, event in rows
    ]


def query_predictions_page(
    db: Session,
    *,
    limit: int = 50,
    offset: int = 0,
    event_id: str | None = None,
    instrument_id: str | None = None,
    model_id: str | None = None,
    horizon: int | None = None,
    direction: str | None = None,
    impact: str | None = None,
    status: str | None = None,
) -> tuple[list[PredictionOut], int]:
    filters = []
    if event_id:
        filters.append(Prediction.event_id == event_id)
    if instrument_id:
        filters.append(Prediction.instrument_id == instrument_id)
    if model_id:
        filters.append(Prediction.model_id == model_id)
    if horizon:
        filters.append(Prediction.horizon_days == horizon)
    if direction:
        filters.append(Prediction.direction == direction)
    if impact:
        filters.append(Prediction.impact_category == impact)
    if status:
        filters.append(Prediction.status == status)

    total = db.scalar(
        select(func.count()).select_from(Prediction).where(*filters)
    ) or 0
    rows = db.execute(
        select(Prediction, ModelRegistry, Instrument, Exchange, PredictionOutcome, NewsEvent)
        .join(ModelRegistry, ModelRegistry.id == Prediction.model_id)
        .join(Instrument, Instrument.id == Prediction.instrument_id)
        .join(Exchange, Exchange.id == Instrument.exchange_id)
        .join(NewsEvent, NewsEvent.id == Prediction.event_id)
        .outerjoin(PredictionOutcome, PredictionOutcome.prediction_id == Prediction.id)
        .where(*filters)
        .order_by(Prediction.predicted_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    items = [
        prediction_to_out(
            prediction,
            model=model,
            instrument=instrument,
            exchange=exchange,
            event=event,
            outcome=outcome,
        )
        for prediction, model, instrument, exchange, outcome, event in rows
    ]
    return items, total


def serialize_event_detail(db: Session, event: NewsEvent) -> EventDetail:
    base = serialize_events(db, [event])[0]
    prediction_outs = fetch_prediction_outs(db, event_id=event.id)
    instrument_ids = select(EventEntity.instrument_id).where(EventEntity.event_id == event.id)
    related_rows = db.scalars(
        select(NewsEvent)
        .join(EventEntity, EventEntity.event_id == NewsEvent.id)
        .where(
            NewsEvent.id != event.id,
            EventEntity.instrument_id.in_(instrument_ids),
        )
        .order_by(NewsEvent.published_at.desc())
        .distinct()
        .limit(6)
    ).all()
    related = serialize_events(db, list(related_rows))
    mention_rows = db.scalars(
        select(EventEntityMention)
        .where(EventEntityMention.event_id == event.id)
        .order_by(EventEntityMention.confidence.desc())
    ).all()
    entity_mentions = [EventEntityMentionOut.model_validate(m) for m in mention_rows]
    cluster_out = None
    if event.cluster_id:
        cluster_row = db.get(EventCluster, event.cluster_id)
        if cluster_row is not None:
            cluster_out = EventClusterOut.model_validate(cluster_row)
    source = db.get(Source, event.source_id)
    raw = event.raw_document
    detail = EventDetail(
        **base.model_dump(),
        original_timezone=event.original_timezone,
        published_at_original=event.published_at_original,
        dedup_group=event.dedup_group,
        raw_document_status=raw.status if raw else None,
        provenance={
            "source_id": event.source_id,
            "source_key": source.key if source else None,
            "source_name": source.name if source else None,
            "raw_document_id": raw.id if raw else None,
            "raw_document_content_hash": raw.content_hash if raw else None,
            "event_content_hash": event.content_hash,
            "first_seen_at": event.first_seen_at.isoformat() if event.first_seen_at else None,
            "synthetic": event.is_synthetic,
            "note": "Only stored metadata is exposed; raw provider payload is not included.",
        },
        entity_mentions=entity_mentions,
        cluster=cluster_out,
        related_events=related,
        predictions=[p.model_dump(mode="json") for p in prediction_outs],
    )
    return detail
