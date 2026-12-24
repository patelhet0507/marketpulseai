from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.backtest import BacktestRecord, chronological_split, compute_metrics
from app.services.metrics import brier_score, expected_calibration_error, roc_auc_binary


def _record(i: int, *, model="m1", event=None, predicted="bullish", actual=None, probs=None):
    timestamp = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(days=i)
    actual = actual or ("bullish" if i % 3 else "bearish")
    return BacktestRecord(
        key=f"e{event or i}|i1|3",
        event_id=f"e{event or i}",
        timestamp=timestamp,
        predicted=predicted,
        probs=probs or {"bullish": 0.6, "bearish": 0.3, "neutral": 0.1},
        actual=actual,
        expected_return=0.01,
        actual_return=0.005,
        model_id=model,
        model_name=f"model-{model}",
        model_version="1.0",
        is_synthetic=False,
    )


def test_chronological_split_has_no_leakage():
    records = [_record(i) for i in range(60)]
    train, validation, test, summary = chronological_split(records, embargo_days=5)

    assert train and validation and test
    assert max(r.timestamp for r in train) < min(r.timestamp for r in validation)
    assert max(r.timestamp for r in validation) < min(r.timestamp for r in test)
    # Embargo: validation/test begin at least 5 days after the previous partition ends.
    assert min(r.timestamp for r in validation) - max(r.timestamp for r in train) >= timedelta(days=5)
    assert min(r.timestamp for r in test) - max(r.timestamp for r in validation) >= timedelta(days=5)
    assert summary.duplicate_events_across_splits == 0

    train_events = {r.event_id for r in train}
    test_events = {r.event_id for r in test}
    assert not (train_events & test_events)


def test_event_grouping_keeps_one_event_in_one_split():
    records = [_record(i) for i in range(60)]
    # Add a second record for an event near the train boundary.
    boundary_event = records[41].event_id
    records.append(
        BacktestRecord(
            key=f"{boundary_event}|i2|3",
            event_id=boundary_event,
            timestamp=records[41].timestamp + timedelta(hours=1),
            predicted="bearish",
            probs={"bullish": 0.2, "bearish": 0.7, "neutral": 0.1},
            actual="bearish",
            expected_return=-0.01,
            actual_return=-0.02,
            model_id="m1",
            model_name="model-m1",
            model_version="1.0",
            is_synthetic=False,
        )
    )
    train, validation, test, summary = chronological_split(records, embargo_days=0)
    partitions = {"train": train, "validation": validation, "test": test}
    containing = [name for name, rows in partitions.items() if any(r.event_id == boundary_event for r in rows)]
    assert len(containing) == 1
    assert summary.duplicate_events_across_splits == 0


def test_metrics_are_scientifically_defined():
    perfect = [
        _record(i, predicted="bullish", actual="bullish", probs={"bullish": 1.0, "bearish": 0.0, "neutral": 0.0})
        for i in range(10)
    ]
    metrics = compute_metrics(perfect)
    assert metrics.accuracy == 1.0
    assert metrics.brier_score == 0.0
    assert metrics.calibration_error == 0.0
    assert metrics.balanced_accuracy == 1.0
    assert metrics.false_positives_per_day == 0.0

    mixed = [
        _record(0, predicted="bullish", actual="bearish"),
        _record(1, predicted="bearish", actual="bearish"),
    ]
    m = compute_metrics(mixed)
    assert m.accuracy == 0.5
    assert m.n == 2


def test_brier_and_auc_known_values():
    y_true = ["bullish", "bearish", "bullish", "neutral"]
    probs = [
        {"bullish": 0.9, "bearish": 0.05, "neutral": 0.05},
        {"bullish": 0.1, "bearish": 0.8, "neutral": 0.1},
        {"bullish": 0.4, "bearish": 0.4, "neutral": 0.2},
        {"bullish": 0.2, "bearish": 0.2, "neutral": 0.6},
    ]
    brier = brier_score(y_true, probs)
    assert brier is not None and 0 < brier < 0.5
    ece, bins = expected_calibration_error(y_true, probs)
    assert ece is not None and bins
    auc = roc_auc_binary(y_true, [p["bullish"] for p in probs])
    assert auc is not None and 0.5 <= auc <= 1.0
