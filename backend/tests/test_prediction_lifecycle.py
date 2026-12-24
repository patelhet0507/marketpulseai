"""Prediction lifecycle: immutability, legal transitions and invalidation."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app.core.config import get_settings
from app.core.errors import ConflictError, ValidationFailure
from app.services.lifecycle import LifecycleService
from app.services.outcomes import OutcomeService


def test_lifecycle_states_and_immutability(seeded_db, make_event, make_prediction):
    db = seeded_db
    prediction = make_prediction(make_event())
    original = {
        "direction": prediction.direction,
        "p_bullish": prediction.p_bullish,
        "p_bearish": prediction.p_bearish,
        "p_neutral": prediction.p_neutral,
        "explanation": prediction.explanation,
        "horizon_days": prediction.horizon_days,
        "model_id": prediction.model_id,
        "predicted_at": prediction.predicted_at,
        "input_hash": prediction.input_hash,
    }
    assert prediction.status == "PREDICTED"
    assert prediction.expires_at is not None
    assert prediction.data_snapshot["event_published_at"] is not None

    service = LifecycleService(db)
    service.transition(prediction, "WAITING_FOR_OUTCOME")
    assert prediction.status == "WAITING_FOR_OUTCOME"
    service.transition(prediction, "WAITING_FOR_OUTCOME")  # idempotent
    assert prediction.status == "WAITING_FOR_OUTCOME"

    with pytest.raises(ValidationFailure):
        service.transition(prediction, "EXPIRED")  # reason required

    service.invalidate(prediction, "Headline was misclassified by the source mapping", actor="tester")
    db.refresh(prediction)
    assert prediction.status == "INVALIDATED"
    assert prediction.invalidation_reason
    for field, value in original.items():
        current = getattr(prediction, field)
        if field == "predicted_at":
            # SQLite returns naive datetimes; compare instants, not tzinfo.
            current = current if current.tzinfo else current.replace(tzinfo=timezone.utc)
            value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        assert current == value, f"{field} must not change"

    with pytest.raises(ConflictError):
        service.transition(prediction, "WAITING_FOR_OUTCOME")


def test_invalid_transition_from_evaluated(seeded_db, make_event, make_prediction, add_price_bars):
    db = seeded_db
    published = datetime(2024, 6, 3, 12, tzinfo=timezone.utc)
    event = make_event(published_at=published)
    prediction = make_prediction(event)
    add_price_bars(
        "AAPL",
        [(date(2024, 6, 3), 100.0), (date(2024, 6, 4), 101.0), (date(2024, 6, 5), 102.0), (date(2024, 6, 6), 103.0)],
    )
    add_price_bars(
        "SPY",
        [(date(2024, 6, 3), 400.0), (date(2024, 6, 4), 401.0), (date(2024, 6, 5), 402.0), (date(2024, 6, 6), 403.0)],
    )

    OutcomeService(db, get_settings()).evaluate_prediction(prediction)
    db.commit()
    db.refresh(prediction)
    assert prediction.status == "EVALUATED"

    with pytest.raises(ConflictError):
        LifecycleService(db).transition(prediction, "WAITING_FOR_OUTCOME")
    with pytest.raises(ConflictError):
        LifecycleService(db).invalidate(prediction, "trying to rewrite history")


def test_invalidate_api_requires_reason_and_preserves_prediction(seeded_db, make_event, make_prediction, client):
    prediction = make_prediction(make_event())
    short = client.post(f"/api/predictions/{prediction.id}/invalidate", json={"reason": "x"})
    assert short.status_code == 422

    response = client.post(
        f"/api/predictions/{prediction.id}/invalidate",
        json={"reason": "Duplicate event from a syndicated source"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "INVALIDATED"
    assert "Duplicate" in body["invalidation_reason"]
    assert body["direction"] == prediction.direction
    assert body["horizon_days"] == prediction.horizon_days


def test_expiry_is_terminal_with_reason(seeded_db, make_event, make_prediction):
    db = seeded_db
    prediction = make_prediction(make_event())
    LifecycleService(db).expire(prediction, "No future prices within the expiry window")
    db.commit()
    assert prediction.status == "EXPIRED"
    assert prediction.expired_at is not None
    assert "expiry window" in prediction.expiry_reason
    with pytest.raises(ConflictError):
        LifecycleService(db).transition(prediction, "EVALUATED")
