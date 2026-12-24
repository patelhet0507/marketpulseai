"""Outcome maturity: trading sessions, holidays, missing bars, expiry, idempotency."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from app.core.config import get_settings
from app.models.ai import PredictionOutcome
from app.services.maturity import MaturityEngine

MONDAY = datetime(2024, 6, 3, 12, tzinfo=timezone.utc)
NOW = datetime(2024, 6, 10, 12, tzinfo=timezone.utc)


def test_maturity_waits_for_third_trading_session(seeded_db, make_event, make_prediction, add_price_bars):
    db = seeded_db
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=3)
    add_price_bars(
        "AAPL",
        [(date(2024, 6, 3), 100.0), (date(2024, 6, 4), 101.0), (date(2024, 6, 5), 102.0)],
    )

    engine = MaturityEngine(db, get_settings())
    first = engine.run(now=NOW)
    assert first.waiting == 1
    assert first.outcome_available == 0
    db.refresh(prediction)
    assert prediction.status == "WAITING_FOR_OUTCOME"

    # Thursday 2024-06-06 is the third session after Monday.
    add_price_bars("AAPL", [(date(2024, 6, 6), 103.0)])
    second = engine.run(now=NOW)
    assert second.outcome_available == 1
    db.refresh(prediction)
    assert prediction.status == "OUTCOME_AVAILABLE"
    assert prediction.outcome_available_at is not None

    third = engine.run(now=NOW)
    assert third.examined == 0  # idempotent: nothing left to advance


def test_holiday_is_skipped_using_exchange_calendar(
    seeded_db, make_event, make_prediction, add_price_bars, add_calendar_days
):
    db = seeded_db
    add_calendar_days("NASDAQ", {date(2024, 6, 4): False, date(2024, 6, 5): True})
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=3)
    # Without the holiday the target would be Thursday; with Tuesday closed it is Friday.
    add_price_bars(
        "AAPL",
        [(date(2024, 6, 3), 100.0), (date(2024, 6, 5), 101.0), (date(2024, 6, 6), 102.0)],
    )
    engine = MaturityEngine(db, get_settings())
    assert engine.run(now=NOW).waiting == 1

    add_price_bars("AAPL", [(date(2024, 6, 7), 103.0)])
    assert engine.run(now=NOW).outcome_available == 1
    db.refresh(prediction)
    assert prediction.status == "OUTCOME_AVAILABLE"


def test_india_and_us_calendars_are_independent(
    seeded_db, make_event, make_prediction, add_price_bars, add_calendar_days
):
    db = seeded_db
    add_calendar_days("NSE", {date(2024, 6, 4): False})  # India holiday only
    india = make_prediction(make_event(ticker="RELIANCE", published_at=MONDAY), horizon=1)
    usa = make_prediction(make_event(ticker="AAPL", published_at=MONDAY), horizon=1)

    add_price_bars("RELIANCE", [(date(2024, 6, 3), 2900.0), (date(2024, 6, 4), 2910.0)])
    add_price_bars("AAPL", [(date(2024, 6, 3), 190.0), (date(2024, 6, 4), 191.0)])

    stats = MaturityEngine(db, get_settings()).run(now=NOW)
    db.refresh(india)
    db.refresh(usa)
    # NSE skips the holiday -> needs 2024-06-05; NASDAQ evaluates on 06-04.
    assert india.status == "WAITING_FOR_OUTCOME"
    assert usa.status == "OUTCOME_AVAILABLE"
    assert stats.waiting == 1 and stats.outcome_available == 1


def test_missing_future_bars_stay_waiting_and_never_neutral(
    seeded_db, make_event, make_prediction, add_price_bars
):
    db = seeded_db
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=3)
    add_price_bars("AAPL", [(date(2024, 6, 3), 100.0)])  # reference only

    MaturityEngine(db, get_settings()).run(now=NOW)
    db.refresh(prediction)
    assert prediction.status == "WAITING_FOR_OUTCOME"
    assert prediction.outcome is None
    assert db.scalar(select(func.count()).select_from(PredictionOutcome)) == 0


def test_future_bar_too_far_after_target_is_not_silently_shifted(
    seeded_db, make_event, make_prediction, add_price_bars
):
    db = seeded_db
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=1)
    add_price_bars("AAPL", [(date(2024, 6, 3), 100.0), (date(2024, 6, 20), 105.0)])
    stats = MaturityEngine(db, get_settings()).run(now=NOW)
    assert stats.waiting == 1
    assert any("possible suspension" in reason for reason in stats.reasons)
    db.refresh(prediction)
    assert prediction.status == "WAITING_FOR_OUTCOME"


def test_delisted_instrument_is_expired_with_reason(
    seeded_db, make_event, make_prediction, add_price_bars
):
    db = seeded_db
    prediction = make_prediction(make_event(published_at=MONDAY))
    instrument = add_price_bars("AAPL", [(date(2024, 6, 3), 100.0)])
    instrument.status = "delisted"
    db.commit()

    stats = MaturityEngine(db, get_settings()).run()
    assert stats.expired == 1
    db.refresh(prediction)
    assert prediction.status == "EXPIRED"
    assert "delisted" in (prediction.expiry_reason or "").lower()


def test_prediction_expires_after_configured_window(seeded_db, make_event, make_prediction):
    db = seeded_db
    prediction = make_prediction(make_event())
    prediction.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    db.commit()

    stats = MaturityEngine(db, get_settings()).run()
    assert stats.expired == 1
    db.refresh(prediction)
    assert prediction.status == "EXPIRED"
    assert "No complete outcome" in (prediction.expiry_reason or "")


def test_maturity_api(seeded_db, make_event, make_prediction, add_price_bars, client):
    db = seeded_db
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=1)
    prediction.expires_at = datetime.now(timezone.utc) + timedelta(days=30)
    db.commit()
    add_price_bars("AAPL", [(date(2024, 6, 3), 100.0), (date(2024, 6, 4), 101.0)])
    response = client.post("/api/predictions/maturity/run")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome_available"] == 1
    assert "reasons" in body

    summary = client.get("/api/research/lifecycle")
    assert summary.status_code == 200
    assert summary.json()["outcome_available"] >= 1
