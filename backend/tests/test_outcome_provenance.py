"""Outcome calculation: adjusted-price consistency, benchmark alignment, provenance."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.errors import ConflictError, ValidationFailure
from app.models.ai import PredictionOutcome
from app.models.market import Instrument, PriceBar
from app.services.outcomes import OutcomeService

MONDAY = datetime(2024, 6, 3, 12, tzinfo=timezone.utc)
REF_DAY = date(2024, 6, 3)
NEXT_DAY = date(2024, 6, 4)


def test_adjusted_prices_are_used_consistently(seeded_db, make_event, make_prediction, add_price_bars):
    db = seeded_db
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=1)
    add_price_bars(
        "AAPL", [(REF_DAY, 100.0), (NEXT_DAY, 110.0)], adj_closes=[90.0, 99.0]
    )
    outcome = OutcomeService(db, get_settings()).evaluate_prediction(prediction)
    assert outcome.stock_price_method == "adj_close"
    assert outcome.reference_price == 90.0
    assert outcome.future_price == 99.0
    assert outcome.stock_return == pytest.approx(0.1, abs=1e-6)


def test_raw_close_fallback_when_adjustment_incomplete(seeded_db, make_event, make_prediction, add_price_bars):
    db = seeded_db
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=1)
    add_price_bars("AAPL", [(REF_DAY, 100.0)], adj_closes=[90.0])
    add_price_bars("AAPL", [(NEXT_DAY, 110.0)], with_adj=False)
    outcome = OutcomeService(db, get_settings()).evaluate_prediction(prediction)
    assert outcome.stock_price_method == "close"
    assert outcome.stock_return == pytest.approx(0.1, abs=1e-6)
    assert "incomplete" in (outcome.notes.get("stock_price_method_note") or "")


def test_benchmark_currency_mismatch_is_not_used(seeded_db, make_event, make_prediction, add_price_bars):
    db = seeded_db
    for ticker in ("SPY", "^GSPC"):
        benchmark = db.scalar(select(Instrument).where(Instrument.ticker == ticker))
        benchmark.currency = "INR"  # incompatible with AAPL (USD)
    db.commit()
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=1)
    add_price_bars("AAPL", [(REF_DAY, 100.0), (NEXT_DAY, 105.0)])
    outcome = OutcomeService(db, get_settings()).evaluate_prediction(prediction)
    assert outcome.benchmark_instrument_id is None
    assert outcome.benchmark_return is None
    assert outcome.abnormal_return is None
    assert "benchmark unavailable" in outcome.notes["benchmark_note"]


def test_outcome_is_traceable_to_source_bars(seeded_db, make_event, make_prediction, add_price_bars):
    db = seeded_db
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=1)
    add_price_bars("AAPL", [(REF_DAY, 100.0), (NEXT_DAY, 105.0)])
    add_price_bars("SPY", [(REF_DAY, 400.0), (NEXT_DAY, 404.0)])
    outcome = OutcomeService(db, get_settings()).evaluate_prediction(prediction)

    reference = db.get(PriceBar, outcome.reference_bar_id)
    future = db.get(PriceBar, outcome.future_bar_id)
    benchmark = db.get(PriceBar, outcome.benchmark_reference_bar_id)
    benchmark_future = db.get(PriceBar, outcome.benchmark_future_bar_id)
    assert reference is not None and future is not None
    assert reference.close == outcome.reference_price
    assert future.close == outcome.future_price
    assert benchmark is not None and benchmark_future is not None
    assert outcome.benchmark_instrument_id is not None
    assert outcome.abnormal_return == pytest.approx(outcome.stock_return - outcome.benchmark_return, abs=1e-6)
    assert outcome.outcome_available_at is not None
    assert outcome.horizon_days == 1


def test_duplicate_outcome_prevention(seeded_db, make_event, make_prediction, add_price_bars):
    db = seeded_db
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=1)
    add_price_bars("AAPL", [(REF_DAY, 100.0), (NEXT_DAY, 105.0)])
    service = OutcomeService(db, get_settings())
    service.evaluate_prediction(prediction)
    db.commit()
    with pytest.raises(ConflictError):
        service.evaluate_prediction(prediction)
    count = db.scalar(
        select(func.count()).select_from(PredictionOutcome).where(PredictionOutcome.prediction_id == prediction.id)
    )
    assert count == 1


def test_missing_future_bar_is_not_labelled(seeded_db, make_event, make_prediction, add_price_bars):
    db = seeded_db
    prediction = make_prediction(make_event(published_at=MONDAY), horizon=3)
    add_price_bars("AAPL", [(REF_DAY, 100.0), (NEXT_DAY, 101.0)])
    with pytest.raises(ValidationFailure, match="not complete"):
        OutcomeService(db, get_settings()).evaluate_prediction(prediction)
    db.commit()
    db.refresh(prediction)
    assert prediction.status == "WAITING_FOR_OUTCOME"
    assert prediction.outcome is None
    assert db.scalar(select(func.count()).select_from(PredictionOutcome)) == 0
