from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import get_settings
from app.schemas.predictions import AIPredictionOutput, DirectionalProbabilities
from app.services.predictions import PredictionService


def test_probabilities_must_sum_to_one():
    with pytest.raises(ValidationError):
        DirectionalProbabilities(bullish=0.8, bearish=0.8, neutral=0.8)


def _output(**overrides):
    payload = dict(
        event_category="earnings_surprise",
        ticker="AAPL",
        exchange="NASDAQ",
        company_name="Apple Inc.",
        sentiment="positive",
        direction="bullish",
        impact_category="high",
        probabilities={"bullish": 0.6, "bearish": 0.2, "neutral": 0.2},
        expected_abnormal_return=0.01,
        horizon_days=3,
        model_confidence=0.6,
        evidence_quality=0.8,
        event_novelty=0.7,
        explanation="A sufficiently long explanation for validation.",
        source_urls=[],
    )
    payload.update(overrides)
    return AIPredictionOutput.model_validate(payload)


def test_direction_must_match_dominant_probability():
    with pytest.raises(ValidationError):
        _output(direction="bearish", probabilities={"bullish": 0.8, "bearish": 0.1, "neutral": 0.1})


def test_uncertain_rejected_when_probability_dominant():
    with pytest.raises(ValidationError):
        _output(direction="uncertain", probabilities={"bullish": 0.9, "bearish": 0.05, "neutral": 0.05})


def test_source_urls_must_be_http():
    with pytest.raises(ValidationError):
        _output(source_urls=["javascript:alert(1)"])


def test_baseline_prediction_is_persisted_and_immutable(seeded_db, make_event):
    db = seeded_db
    event = make_event(headline="Apple beats quarterly earnings expectations")
    service = PredictionService(db, get_settings())

    first = service.predict_event(event, horizon_days=3)
    assert len(first.created) == 1
    prediction = first.created[0]
    assert prediction.direction in {"bullish", "bearish", "neutral", "uncertain"}
    assert abs(prediction.p_bullish + prediction.p_bearish + prediction.p_neutral - 1) < 0.01
    assert prediction.is_calibrated is False
    assert prediction.status == "PREDICTED"
    assert prediction.explanation and "uncalibrated" in prediction.explanation.lower()

    second = service.predict_event(event, horizon_days=3)
    assert second.created == []
    assert any("already exists" in skip["reason"] for skip in second.skipped)


def test_unavailable_model_is_skipped_honestly(seeded_db, make_event):
    db = seeded_db
    event = make_event()
    service = PredictionService(db, get_settings())
    result = service.predict_event(event, horizon_days=1, model_keys=["finbert"])
    assert result.created == []
    assert result.skipped, "unavailable model must be reported"
    assert "ENABLE_TRANSFORMERS" in result.skipped[0]["reason"] or "missing dependency" in result.skipped[0]["reason"]
