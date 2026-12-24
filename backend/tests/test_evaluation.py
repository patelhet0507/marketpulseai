"""Evaluation metrics, insufficient-sample handling and model comparison."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models.ai import ModelRegistry
from app.services.evaluation import (
    EvaluationRecord,
    build_evaluation,
    build_lifecycle_summary,
    direction_metrics,
    operational_metrics,
    return_metrics,
)
from app.services.model_comparison import build_model_comparison
from app.services.outcomes import OutcomeService

MONDAY = datetime(2024, 6, 3, 12, tzinfo=timezone.utc)


def _record(
    index: int,
    *,
    model_id: str = "m1",
    model_name: str = "model-1",
    predicted: str = "bullish",
    actual: str = "bullish",
    probs: dict | None = None,
    expected: float | None = 0.01,
    actual_ar: float | None = 0.02,
    impact: str = "high",
    horizon: int = 3,
    is_synthetic: bool = False,
) -> EvaluationRecord:
    stamp = MONDAY + timedelta(days=index)
    return EvaluationRecord(
        prediction_id=f"p{model_id}-{index}",
        event_id=f"e{index}",
        instrument_id="i1",
        model_id=model_id,
        model_name=model_name,
        model_version="1.0",
        horizon=horizon,
        predicted=predicted,
        probs=probs or {"bullish": 1.0, "bearish": 0.0, "neutral": 0.0},
        actual=actual,
        expected_return=expected,
        actual_abnormal=actual_ar,
        stock_return=(actual_ar or 0) + 0.01,
        benchmark_return=0.01,
        impact=impact,
        event_published_at=stamp,
        predicted_at=stamp,
        evaluated_at=stamp + timedelta(days=5),
        sector="Technology",
        country="US",
        category="earnings_surprise",
        is_synthetic=is_synthetic,
    )


def test_perfect_direction_metrics():
    records = [_record(i, probs={"bullish": 1.0, "bearish": 0.0, "neutral": 0.0}) for i in range(12)]
    metrics = direction_metrics(records, min_samples=10)
    assert metrics.status == "EVALUATED"
    assert metrics.n == 12
    assert metrics.accuracy == 1.0
    assert metrics.balanced_accuracy == 1.0
    assert metrics.brier_score == 0.0
    assert metrics.calibration_error == 0.0
    assert metrics.confusion is not None


def test_insufficient_sample_withholds_metrics():
    metrics = direction_metrics([_record(i) for i in range(5)], min_samples=10)
    assert metrics.status == "INSUFFICIENT_DATA"
    assert metrics.n == 5
    assert metrics.accuracy is None
    assert metrics.brier_score is None


def test_abstentions_are_reported_not_dropped():
    records = [_record(i) for i in range(10)] + [
        _record(10, predicted="uncertain"),
        _record(11, predicted="uncertain"),
    ]
    metrics = direction_metrics(records, min_samples=10)
    assert metrics.status == "EVALUATED"
    assert metrics.abstentions == 2
    assert metrics.evaluable == 10
    assert metrics.coverage == pytest.approx(10 / 12, abs=1e-6)
    assert metrics.accuracy_conservative == pytest.approx(10 / 12, abs=1e-6)


def test_return_metrics_known_values():
    records = [
        _record(0, expected=0.01, actual_ar=0.02),
        _record(1, expected=-0.01, actual_ar=-0.02),
    ]
    metrics = return_metrics(records, min_samples=2)
    assert metrics.status == "EVALUATED"
    assert metrics.mae == pytest.approx(0.01, abs=1e-9)
    assert metrics.rmse == pytest.approx(0.01, abs=1e-9)
    assert metrics.mean_abnormal_return == pytest.approx(0.0, abs=1e-9)
    assert metrics.median_abnormal_return == pytest.approx(0.0, abs=1e-9)
    assert "p50" in metrics.error_quantiles


def test_operational_false_positive_and_negative_counts():
    records = [
        _record(0, predicted="bullish", actual="bearish"),
        _record(1, predicted="bullish", actual="bullish"),
        _record(2, predicted="bearish", actual="bullish"),
        _record(3, predicted="neutral", actual="neutral"),
    ]
    ops = operational_metrics(records, awaiting=2, expired=1, invalidated=1, excluded_synthetic=3)
    assert ops.false_positive_n == 1
    assert ops.false_positive_rate == pytest.approx(1 / 2, abs=1e-6)  # 1 of 2 non-bullish actuals
    assert ops.false_negative_n == 1
    assert ops.false_negative_rate == pytest.approx(1 / 2, abs=1e-6)  # 1 of 2 bullish actuals
    assert ops.awaiting_outcomes == 2
    assert ops.exclusion_reasons["synthetic_demo"] == 3


def test_empty_evaluation_is_honest(seeded_db):
    settings = get_settings()
    report = build_evaluation(seeded_db, settings)
    assert report.models == []
    assert report.window.event_start is None
    assert report.coverage.predictions_total == 0
    assert report.status_summary == {}
    assert any("No real evaluated predictions" in note for note in report.notes)


def test_populated_evaluation_and_comparison(seeded_db, make_event, make_prediction, add_price_bars, monkeypatch):
    db = seeded_db
    settings = get_settings()
    monkeypatch.setattr(settings, "evaluation_min_samples", 1)
    event = make_event(published_at=MONDAY)
    add_price_bars("AAPL", [(date(2024, 6, 3), 100.0), (date(2024, 6, 4), 101.0), (date(2024, 6, 5), 102.0), (date(2024, 6, 6), 103.0)])
    add_price_bars("SPY", [(date(2024, 6, 3), 400.0), (date(2024, 6, 4), 401.0), (date(2024, 6, 5), 402.0), (date(2024, 6, 6), 403.0)])

    first = make_prediction(event, model_keys=["baseline"])
    second = make_prediction(event, model_keys=["ensemble"])
    service = OutcomeService(db, settings)
    service.evaluate_prediction(first)
    service.evaluate_prediction(second)
    db.commit()

    report = build_evaluation(db, settings)
    assert len(report.models) == 2
    assert all(model.direction.n == 1 for model in report.models)
    assert all(model.status in {"EVALUATED", "PARTIALLY_EVALUATED", "INSUFFICIENT_DATA"} for model in report.models)
    assert report.coverage.predictions_evaluated == 2
    assert report.by_market  # breakdown computed from actual data
    lifecycle = build_lifecycle_summary(db)
    assert lifecycle.evaluated == 2

    comparison = build_model_comparison(db, settings, horizon=3)
    assert comparison.common_keys == 1
    assert comparison.populations_identical is True
    available = [row for row in comparison.rows if row.role == "MODEL" and row.availability == "AVAILABLE"]
    assert {row.model_name for row in available} >= {"baseline-heuristic", "hybrid-ensemble"}
    assert all(row.common_evaluated == 1 for row in available)
    unavailable = [row for row in comparison.rows if row.availability == "NOT_AVAILABLE"]
    assert unavailable, "unregistered model families must be marked NOT_AVAILABLE"
    assert all(row.accuracy_common is None for row in unavailable)
    assert any(row.role == "REFERENCE" for row in comparison.rows)
