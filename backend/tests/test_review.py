"""Human review workflow: append-only history and untouched source records."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.errors import NotFoundError, ValidationFailure
from app.models.events import EventEntity
from app.models.user import AuditLog, ReviewAction
from app.schemas.user import ReviewActionCreate
from app.services.review import (
    build_review_queue,
    create_review_action,
    item_history,
)


def _mapping_payload(entity_id: str, **overrides) -> ReviewActionCreate:
    payload = dict(
        item_type="mapping",
        item_id=entity_id,
        decision="CORRECT",
        corrected_value={"mapping_class": "INDIRECT"},
        reason="Ticker is only mentioned in the article body, not the headline",
        reviewer="analyst-1",
    )
    payload.update(overrides)
    return ReviewActionCreate(**payload)


def test_review_queue_and_append_only_history(seeded_db, make_event):
    db = seeded_db
    event = make_event(headline="Apple beats quarterly earnings expectations")
    entity = db.scalar(select(EventEntity).where(EventEntity.event_id == event.id))
    entity.review_status = "NEEDS_REVIEW"
    db.commit()

    queue = build_review_queue(db, item_type="mapping")
    assert any(item.item_id == entity.id for item in queue)

    first = create_review_action(db, _mapping_payload(entity.id))
    assert first.original_value["mapping_class"] == "DIRECT"
    assert first.original_value["instrument_id"] == entity.instrument_id
    assert first.corrected_value == {"mapping_class": "INDIRECT"}

    db.expire_all()
    refreshed = db.get(EventEntity, entity.id)
    # The extracted source values are never overwritten...
    assert refreshed.mapping_class == "DIRECT"
    assert refreshed.instrument_id == entity.instrument_id
    # ...only review state changes.
    assert refreshed.review_status == "CORRECTED"

    second = create_review_action(
        db,
        _mapping_payload(entity.id, decision="CONFIRM", corrected_value={}, reason="Checked against the filing"),
    )
    assert second.decision == "CONFIRM"

    history = item_history(db, "mapping", entity.id)
    assert len(history) == 2
    assert history[0].id == second.id  # newest first
    assert history[1].id == first.id

    audit_actions = db.scalars(select(AuditLog.action).where(AuditLog.entity_id == entity.id)).all()
    assert any(action.startswith("review.mapping") for action in audit_actions)


def test_review_validation(seeded_db, make_event):
    db = seeded_db
    event = make_event()
    entity = db.scalar(select(EventEntity).where(EventEntity.event_id == event.id))

    with pytest.raises(ValidationFailure):
        create_review_action(db, _mapping_payload(entity.id, corrected_value={}))
    with pytest.raises(ValidationFailure):
        create_review_action(db, _mapping_payload(entity.id, corrected_value={"instrument_id": "does-not-exist"}))
    with pytest.raises(ValidationFailure):
        create_review_action(db, _mapping_payload(entity.id, corrected_value={"secret": "x"}))
    with pytest.raises(ValidationFailure):
        create_review_action(db, _mapping_payload(entity.id, decision="CONFIRM", corrected_value={"mapping_class": "DIRECT"}))
    with pytest.raises(NotFoundError):
        create_review_action(db, _mapping_payload("00000000-0000-0000-0000-000000000000"))


def test_review_api(seeded_db, make_event, client):
    db = seeded_db
    event = make_event()
    entity = db.scalar(select(EventEntity).where(EventEntity.event_id == event.id))
    entity.review_status = "NEEDS_REVIEW"
    db.commit()

    queue = client.get("/api/review/queue?item_type=mapping")
    assert queue.status_code == 200
    assert any(item["item_id"] == entity.id for item in queue.json())

    response = client.post(
        "/api/review/actions",
        json={
            "item_type": "mapping",
            "item_id": entity.id,
            "decision": "REJECT",
            "corrected_value": {},
            "reason": "Company name is ambiguous with another issuer",
            "reviewer": "analyst-2",
        },
    )
    assert response.status_code == 200, response.text
    action_id = response.json()["id"]

    history = client.get(f"/api/review/actions/mapping/{entity.id}")
    assert history.status_code == 200
    assert any(row["id"] == action_id for row in history.json())
