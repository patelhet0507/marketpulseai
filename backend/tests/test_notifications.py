from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import func, select

from app.core.config import get_settings
from app.models.ai import Prediction
from app.models.events import NewsEvent
from app.models.user import Notification, User, UserSettings
from app.services.notifications import (
    NotificationService,
    compute_priority,
    in_quiet_hours,
    models_disagree,
)


def _prediction(**overrides):
    base = dict(
        id="p1",
        instrument_id="i1",
        horizon_days=3,
        direction="bullish",
        impact_category="high",
        confidence=0.7,
        evidence_quality=0.8,
        p_bullish=0.6,
        p_bearish=0.2,
        p_neutral=0.2,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_quiet_hours_overnight():
    assert in_quiet_hours(datetime(2024, 1, 1, 23, 0, tzinfo=timezone.utc), "22:00", "07:00")
    assert in_quiet_hours(datetime(2024, 1, 1, 6, 0, tzinfo=timezone.utc), "22:00", "07:00")
    assert not in_quiet_hours(datetime(2024, 1, 1, 12, 0, tzinfo=timezone.utc), "22:00", "07:00")
    assert not in_quiet_hours(datetime(2024, 1, 1, 12, 0, tzinfo=timezone.utc), None, None)


def test_model_disagreement_detection():
    predictions = [
        _prediction(direction="bullish", p_bullish=0.8, p_bearish=0.1),
        _prediction(id="p2", direction="bearish", p_bullish=0.2, p_bearish=0.7),
    ]
    assert models_disagree(predictions) is True
    assert models_disagree(predictions, margin=0.9) is False
    assert models_disagree([_prediction()]) is False


def test_priority_rules():
    source = SimpleNamespace(reliability_level="A")
    event = SimpleNamespace(id="e1")
    assert compute_priority(event, [], source) == "LOW"
    high = compute_priority(event, [_prediction(impact_category="high")], source)
    assert high == "HIGH"
    critical = compute_priority(event, [_prediction(impact_category="critical")], source)
    assert critical == "CRITICAL"
    weak = compute_priority(event, [_prediction(impact_category="critical", evidence_quality=0.2)], source)
    assert weak in {"LOW", "MEDIUM"}
    rumour = compute_priority(event, [_prediction(impact_category="critical")], SimpleNamespace(reliability_level="D"))
    assert rumour in {"LOW", "MEDIUM"}
    disagreement = compute_priority(
        event,
        [_prediction(impact_category="high"), _prediction(id="p2", impact_category="high")],
        source,
        disagreement=True,
    )
    assert disagreement == "CRITICAL"


def test_notification_preferences_and_data_quality_deduplication(demo_db):
    from app.models.user import User

    owner = demo_db.query(User).first()
    settings_row = demo_db.scalar(select(UserSettings).where(
        UserSettings.user_id == owner.id, UserSettings.key == "notifications"
    ))
    settings_row.value = {
        **(settings_row.value or {}),
        "notify_on_data_quality_warnings": True,
        "min_priority": "MEDIUM",
        "push_enabled": False,
        "quiet_hours_start": None,
        "quiet_hours_end": None,
    }
    demo_db.commit()
    service = NotificationService(demo_db, get_settings())
    first = service.on_data_quality_warning("instrument-1", "MISSING_ADJUSTED_CLOSE", "SUSPECT", "csv-import")
    second = service.on_data_quality_warning("instrument-1", "MISSING_ADJUSTED_CLOSE", "SUSPECT", "csv-import")
    assert len(first) == 1
    assert second == []
    assert first[0].meta["trigger"] == "data_quality_warning"


def test_push_stays_unconfigured_without_backend_credentials(demo_db):
    owner = demo_db.query(User).first()
    row = Notification(
        user_id=owner.id, title="Fixture", body="No external push", priority="LOW",
        channel="push", status="pending", dedup_key=f"{owner.id}:push:offline-test",
    )
    demo_db.add(row)
    demo_db.flush()
    sent = NotificationService(demo_db, get_settings().model_copy(update={
        "fcm_enabled": False, "fcm_service_account_json": "",
    })).dispatch_push(row, user_id=owner.id)
    assert sent is False
    assert row.status == "failed"
    assert row.meta["delivery_status"] == "PUSH_NOT_CONFIGURED"


def test_demo_event_notifications_are_off_by_default(demo_db):
    event = demo_db.scalar(select(NewsEvent).where(NewsEvent.is_synthetic.is_(True)))
    predictions = demo_db.scalars(select(Prediction).where(Prediction.event_id == event.id)).all()
    assert NotificationService(demo_db, get_settings()).on_event_created(event, list(predictions)) == []


def test_notification_deduplication(demo_db):
    db = demo_db
    from app.services.auth import ensure_bootstrap_owner

    owner = ensure_bootstrap_owner(db)
    row = db.scalar(select(UserSettings).where(UserSettings.user_id == owner.id, UserSettings.key == "notifications"))
    row.value = {
        **row.value,
        "min_priority": "LOW",
        "min_confidence": 0.0,
        "min_impact": "low",
        "quiet_hours_start": None,
        "quiet_hours_end": None,
        "notify_demo_events": True,
    }
    db.commit()

    event = db.scalar(select(NewsEvent).where(NewsEvent.is_synthetic.is_(True)))
    predictions = db.scalars(select(Prediction).where(Prediction.event_id == event.id)).all()
    service = NotificationService(db, get_settings())

    first = service.on_event_created(event, list(predictions))
    second = service.on_event_created(event, list(predictions))
    assert len(first) == 2  # event trigger + one prediction trigger
    assert len(second) == 0  # both trigger keys deduplicated for the same user
    count = db.scalar(
        select(func.count()).select_from(Notification).where(Notification.event_id == event.id)
    )
    assert count == 2
