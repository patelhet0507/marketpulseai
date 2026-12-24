"""Lightweight human-review workflow.

Review actions are append-only. The original extracted values are captured
server-side at review time and are never overwritten; a correction lives in the
review history alongside the untouched source record.
"""

from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, ValidationFailure
from app.models.events import EventEntity, EventEntityMention, NewsEvent
from app.models.market import Exchange, Instrument
from app.models.sources import Source
from app.models.user import ReviewAction
from app.schemas.user import ReviewActionCreate, ReviewActionOut, ReviewQueueItemOut
from app.services.audit import record_audit

MAPPING_CLASSES = {"DIRECT", "INDIRECT", "SECTOR_LEVEL", "MARKET_WIDE", "UNVERIFIED"}


def _action_out(row: ReviewAction) -> ReviewActionOut:
    return ReviewActionOut.model_validate(row)


def _latest_actions(db: Session, item_type: str, item_ids: list[str]) -> dict[str, ReviewActionOut]:
    if not item_ids:
        return {}
    rows = db.scalars(
        select(ReviewAction)
        .where(ReviewAction.item_type == item_type, ReviewAction.item_id.in_(item_ids))
        .order_by(ReviewAction.created_at.desc())
    ).all()
    latest: dict[str, ReviewActionOut] = {}
    for row in rows:
        latest.setdefault(row.item_id, _action_out(row))
    return latest


def build_review_queue(db: Session, *, limit: int = 100, item_type: str | None = None) -> list[ReviewQueueItemOut]:
    items: list[ReviewQueueItemOut] = []

    if item_type in (None, "mapping"):
        rows = db.execute(
            select(EventEntity, Instrument, Exchange, NewsEvent)
            .join(Instrument, Instrument.id == EventEntity.instrument_id)
            .join(Exchange, Exchange.id == Instrument.exchange_id)
            .join(NewsEvent, NewsEvent.id == EventEntity.event_id)
            .where(
                or_(
                    EventEntity.review_status == "NEEDS_REVIEW",
                    EventEntity.mapping_class == "UNVERIFIED",
                    EventEntity.confidence < 0.55,
                )
            )
            .order_by(NewsEvent.published_at.desc())
            .limit(limit)
        ).all()
        latest = _latest_actions(db, "mapping", [entity.id for entity, *_ in rows])
        for entity, instrument, exchange, event in rows:
            reason = (
                "Unverified mapping"
                if entity.mapping_class == "UNVERIFIED"
                else "Low confidence mapping"
                if entity.confidence < 0.55
                else "Flagged for review"
            )
            items.append(
                ReviewQueueItemOut(
                    item_type="mapping",
                    item_id=entity.id,
                    title=f"{instrument.ticker} · {event.headline[:110]}",
                    subtitle=f"{instrument.name} ({exchange.code}) · role {entity.role}",
                    reason=reason,
                    confidence=entity.confidence,
                    mapping_class=entity.mapping_class,
                    event_id=event.id,
                    instrument_id=instrument.id,
                    current_value={
                        "instrument_id": instrument.id,
                        "ticker": instrument.ticker,
                        "exchange": exchange.code,
                        "role": entity.role,
                        "mapping_class": entity.mapping_class,
                        "confidence": entity.confidence,
                        "relevance": entity.relevance,
                        "sentiment": entity.sentiment,
                        "evidence": entity.evidence or {},
                    },
                    latest_action=latest.get(entity.id),
                )
            )

    if item_type in (None, "event_classification"):
        events = db.scalars(
            select(NewsEvent)
            .where(or_(NewsEvent.event_category == "other", NewsEvent.evidence_quality < 0.45))
            .order_by(NewsEvent.published_at.desc())
            .limit(limit)
        ).all()
        latest = _latest_actions(db, "event_classification", [event.id for event in events])
        for event in events:
            reason = (
                "Ambiguous event classification"
                if event.event_category == "other"
                else "Low evidence quality"
            )
            items.append(
                ReviewQueueItemOut(
                    item_type="event_classification",
                    item_id=event.id,
                    title=event.headline[:130],
                    subtitle=f"category {event.event_category} · evidence {event.evidence_quality:.0%}",
                    reason=reason,
                    confidence=event.evidence_quality,
                    mapping_class=None,
                    event_id=event.id,
                    instrument_id=None,
                    current_value={
                        "event_category": event.event_category,
                        "sentiment": event.sentiment,
                        "evidence_quality": event.evidence_quality,
                        "source_id": event.source_id,
                    },
                    latest_action=latest.get(event.id),
                )
            )

    if item_type in (None, "source_quality"):
        sources = db.scalars(
            select(Source).where(Source.reliability_level == "D", Source.enabled.is_(True)).limit(20)
        ).all()
        latest = _latest_actions(db, "source_quality", [source.id for source in sources])
        for source in sources:
            items.append(
                ReviewQueueItemOut(
                    item_type="source_quality",
                    item_id=source.id,
                    title=source.name,
                    subtitle=f"{source.category} · reliability D",
                    reason="Low-reliability source enabled",
                    confidence=None,
                    mapping_class=None,
                    event_id=None,
                    instrument_id=None,
                    current_value={
                        "reliability_level": source.reliability_level,
                        "category": source.category,
                        "last_outcome": source.last_outcome,
                    },
                    latest_action=latest.get(source.id),
                )
            )
    if item_type in (None, "entity_mention"):
        mentions = db.scalars(
            select(EventEntityMention)
            .where(
                or_(
                    EventEntityMention.resolution_state == "ambiguous",
                    EventEntityMention.confidence < 0.6,
                )
            )
            .order_by(EventEntityMention.created_at.desc())
            .limit(limit)
        ).all()
        latest = _latest_actions(db, "entity_mention", [m.id for m in mentions])
        for mention in mentions:
            event = db.get(NewsEvent, mention.event_id)
            items.append(
                ReviewQueueItemOut(
                    item_type="entity_mention",
                    item_id=mention.id,
                    title=f"{mention.mention_text} · {mention.mention_type}",
                    subtitle=(event.headline[:110] if event else "deleted event"),
                    reason=(
                        "Ambiguous entity mention"
                        if mention.resolution_state == "ambiguous"
                        else "Low-confidence entity mention"
                    ),
                    confidence=mention.confidence,
                    mapping_class=None,
                    event_id=mention.event_id,
                    instrument_id=mention.resolved_instrument_id,
                    current_value={
                        "mention_text": mention.mention_text,
                        "mention_type": mention.mention_type,
                        "resolution_state": mention.resolution_state,
                        "resolved_instrument_id": mention.resolved_instrument_id,
                        "confidence": mention.confidence,
                        "evidence": mention.evidence or {},
                    },
                    latest_action=latest.get(mention.id),
                )
            )
    return items[: limit * 2]


def _capture_original(db: Session, item_type: str, item_id: str) -> dict:
    if item_type == "mapping":
        entity = db.get(EventEntity, item_id)
        if entity is None:
            raise NotFoundError(f"Mapping entity not found: {item_id}")
        instrument = db.get(Instrument, entity.instrument_id)
        exchange = db.get(Exchange, instrument.exchange_id) if instrument else None
        return {
            "instrument_id": entity.instrument_id,
            "ticker": instrument.ticker if instrument else None,
            "exchange": exchange.code if exchange else None,
            "role": entity.role,
            "mapping_class": entity.mapping_class,
            "confidence": entity.confidence,
            "relevance": entity.relevance,
            "sentiment": entity.sentiment,
            "evidence": entity.evidence or {},
        }
    if item_type == "event_classification":
        event = db.get(NewsEvent, item_id)
        if event is None:
            raise NotFoundError(f"Event not found: {item_id}")
        return {
            "event_category": event.event_category,
            "sentiment": event.sentiment,
            "evidence_quality": event.evidence_quality,
            "headline": event.headline,
        }
    if item_type == "entity_mention":
        mention = db.get(EventEntityMention, item_id)
        if mention is None:
            raise NotFoundError(f"Entity mention not found: {item_id}")
        return {
            "mention_text": mention.mention_text,
            "mention_type": mention.mention_type,
            "resolution_state": mention.resolution_state,
            "resolved_instrument_id": mention.resolved_instrument_id,
            "confidence": mention.confidence,
            "evidence": mention.evidence or {},
        }
    if item_type == "source_quality":
        source = db.get(Source, item_id)
        if source is None:
            raise NotFoundError(f"Source not found: {item_id}")
        return {
            "reliability_level": source.reliability_level,
            "category": source.category,
            "name": source.name,
        }
    raise ValidationFailure(f"Unknown review item type: {item_type}")


def _validate_correction(db: Session, item_type: str, corrected: dict) -> dict:
    if item_type == "mapping":
        allowed = {"instrument_id", "role", "mapping_class"}
        unknown = set(corrected) - allowed
        if unknown:
            raise ValidationFailure(f"Unsupported mapping correction fields: {sorted(unknown)}")
        if "instrument_id" in corrected and db.get(Instrument, str(corrected["instrument_id"])) is None:
            raise ValidationFailure("Corrected instrument_id does not exist")
        if "mapping_class" in corrected and corrected["mapping_class"] not in MAPPING_CLASSES:
            raise ValidationFailure(f"mapping_class must be one of {sorted(MAPPING_CLASSES)}")
        if "role" in corrected:
            role = str(corrected["role"])
            if not role or len(role) > 32:
                raise ValidationFailure("role must be 1-32 characters")
        return corrected
    if item_type == "event_classification":
        allowed = {"event_category", "sentiment"}
        unknown = set(corrected) - allowed
        if unknown:
            raise ValidationFailure(f"Unsupported event correction fields: {sorted(unknown)}")
        if "event_category" in corrected:
            category = str(corrected["event_category"]).strip()
            if not category or len(category) > 64:
                raise ValidationFailure("event_category must be 1-64 characters")
            corrected["event_category"] = category
        if "sentiment" in corrected and corrected["sentiment"] not in {"positive", "negative", "neutral", "mixed"}:
            raise ValidationFailure("Invalid sentiment")
        return corrected
    if item_type == "entity_mention":
        allowed = {"resolution_state", "resolved_instrument_id"}
        unknown = set(corrected) - allowed
        if unknown:
            raise ValidationFailure(f"Unsupported entity mention correction fields: {sorted(unknown)}")
        if "resolution_state" in corrected and corrected["resolution_state"] not in {
            "resolved", "ambiguous", "unresolved"
        }:
            raise ValidationFailure("resolution_state must be resolved, ambiguous or unresolved")
        if "resolved_instrument_id" in corrected and corrected["resolved_instrument_id"] is not None:
            if db.get(Instrument, str(corrected["resolved_instrument_id"])) is None:
                raise ValidationFailure("Corrected resolved_instrument_id does not exist")
        if corrected.get("resolution_state") == "resolved" and not corrected.get("resolved_instrument_id"):
            raise ValidationFailure(
                "resolution_state=resolved requires a corrected resolved_instrument_id; "
                "a mention is never silently promoted to a confirmed link"
            )
        return corrected
    if item_type == "source_quality":
        allowed = {"reliability_level"}
        unknown = set(corrected) - allowed
        if unknown:
            raise ValidationFailure(f"Unsupported source correction fields: {sorted(unknown)}")
        if "reliability_level" in corrected and corrected["reliability_level"] not in {"A", "B", "C", "D"}:
            raise ValidationFailure("reliability_level must be A, B, C or D")
        return corrected
    raise ValidationFailure(f"Unknown review item type: {item_type}")


def create_review_action(
    db: Session, payload: ReviewActionCreate, *, ip_address: str | None = None
) -> ReviewActionOut:
    original = _capture_original(db, payload.item_type, payload.item_id)
    corrected = _validate_correction(db, payload.item_type, dict(payload.corrected_value))
    if payload.decision == "CORRECT" and not corrected:
        raise ValidationFailure("A CORRECT decision requires corrected_value")
    if payload.decision != "CORRECT" and corrected:
        raise ValidationFailure("corrected_value is only allowed with decision=CORRECT")

    action = ReviewAction(
        item_type=payload.item_type,
        item_id=payload.item_id,
        decision=payload.decision,
        original_value=original,
        corrected_value=corrected,
        reason=payload.reason,
        reviewer=payload.reviewer,
    )
    db.add(action)
    db.flush()

    # Only the review state changes on the source record; extracted values stay.
    if payload.item_type == "mapping":
        entity = db.get(EventEntity, payload.item_id)
        if entity is not None:
            entity.review_status = {
                "CONFIRM": "CONFIRMED", "CORRECT": "CORRECTED", "REJECT": "REJECTED"
            }[payload.decision]
    elif payload.item_type == "entity_mention":
        mention = db.get(EventEntityMention, payload.item_id)
        if mention is not None:
            mention.review_status = {
                "CONFIRM": "CONFIRMED", "CORRECT": "CORRECTED", "REJECT": "REJECTED"
            }[payload.decision]

    record_audit(
        db,
        actor=payload.reviewer,
        action=f"review.{payload.item_type}.{payload.decision.lower()}",
        entity_type=payload.item_type,
        entity_id=payload.item_id,
        detail={"reason": payload.reason, "review_action_id": action.id},
        ip_address=ip_address,
    )
    db.commit()
    return _action_out(action)


def list_review_actions(
    db: Session,
    *,
    item_type: str | None = None,
    item_id: str | None = None,
    limit: int = 100,
) -> list[ReviewActionOut]:
    query = select(ReviewAction).order_by(ReviewAction.created_at.desc()).limit(limit)
    if item_type:
        query = query.where(ReviewAction.item_type == item_type)
    if item_id:
        query = query.where(ReviewAction.item_id == item_id)
    return [_action_out(row) for row in db.scalars(query).all()]


def item_history(db: Session, item_type: str, item_id: str) -> list[ReviewActionOut]:
    return list_review_actions(db, item_type=item_type, item_id=item_id, limit=200)
