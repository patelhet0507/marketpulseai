from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import ConflictError, ValidationFailure
from app.models.ai import PredictionOutcome
from app.models.market import Instrument, PriceBar
from app.services.outcomes import OutcomeService
from app.services.predictions import PredictionService


def _add_price_series(
    db,
    ticker: str,
    start_price: float,
    start_at: datetime,
    days: int = 30,
    synthetic: bool = True,
    synthetic_indices: set[int] | None = None,
):
    instrument = db.scalar(select(Instrument).where(Instrument.ticker == ticker))
    assert instrument is not None
    for i in range(days):
        close = start_price * (1 + 0.002 * i)
        is_synthetic = synthetic if synthetic_indices is None else i in synthetic_indices
        db.add(
            PriceBar(
                instrument_id=instrument.id,
                interval="1d",
                timestamp=start_at + timedelta(days=i),
                open=close,
                high=close * 1.01,
                low=close * 0.99,
                close=close,
                volume=1000,
                currency=instrument.currency,
                source="test-fixture",
                is_synthetic=is_synthetic,
            )
        )
    db.commit()


def test_synthetic_prices_refused_then_allowed_and_immutable(seeded_db, make_event):
    db = seeded_db
    event = make_event(published_at=datetime.now(timezone.utc) - timedelta(days=10))
    prediction = PredictionService(db, get_settings()).predict_event(event, horizon_days=3).created[0]
    original = (prediction.p_bullish, prediction.p_bearish, prediction.p_neutral, prediction.direction)

    _add_price_series(db, "AAPL", 100.0, datetime.now(timezone.utc) - timedelta(days=30))
    _add_price_series(db, "SPY", 400.0, datetime.now(timezone.utc) - timedelta(days=30))

    service = OutcomeService(db, get_settings())
    with pytest.raises(ValidationFailure, match="Synthetic"):
        service.evaluate_prediction(prediction)
    db.rollback()

    outcome = service.evaluate_prediction(prediction, allow_synthetic=True)
    assert outcome.is_synthetic is True
    assert outcome.stock_return is not None
    assert outcome.benchmark_return is not None
    assert outcome.abnormal_return is not None
    assert outcome.outcome_label in {"bullish", "bearish", "neutral"}
    assert outcome.price_source == "test-fixture"

    # Predictions themselves never change, only lifecycle status.
    assert (prediction.p_bullish, prediction.p_bearish, prediction.p_neutral, prediction.direction) == original
    assert prediction.status == "EVALUATED"

    with pytest.raises(ConflictError):
        service.evaluate_prediction(prediction, allow_synthetic=True)
    assert db.scalar(select(PredictionOutcome).where(PredictionOutcome.prediction_id == prediction.id))


def test_single_synthetic_bar_in_window_is_refused(seeded_db, make_event):
    """Mixed real/synthetic history must never silently enter evaluation."""
    db = seeded_db
    start_at = datetime.now(timezone.utc) - timedelta(days=30)
    event = make_event(published_at=datetime.now(timezone.utc) - timedelta(days=10))
    prediction = PredictionService(db, get_settings()).predict_event(event, horizon_days=3).created[0]

    # Real endpoints, one synthetic bar inside the [reference, future] window.
    _add_price_series(db, "AAPL", 100.0, start_at, synthetic=False, synthetic_indices={21})
    _add_price_series(db, "SPY", 400.0, start_at, synthetic=False)

    with pytest.raises(ValidationFailure, match="synthetic bar"):
        OutcomeService(db, get_settings()).evaluate_prediction(prediction)
    db.rollback()
