"""Temporal leakage audit: business-day embargo and integrity exclusions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.backtest import BacktestRecord, audit_integrity, chronological_split


def _record(index: int, **overrides) -> BacktestRecord:
    timestamp = overrides.pop("timestamp", datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(days=index))
    base = dict(
        key=f"e{index}|i1|3",
        event_id=f"e{index}",
        timestamp=timestamp,
        predicted="bullish",
        probs={"bullish": 0.6, "bearish": 0.3, "neutral": 0.1},
        actual="bullish",
        expected_return=0.01,
        actual_return=0.01,
        model_id="m1",
        model_name="model-1",
        model_version="1.0",
        is_synthetic=False,
        predicted_at=timestamp + timedelta(hours=1),
        future_at=timestamp + timedelta(days=3),
        stock_return=None,
        benchmark_return=None,
    )
    base.update(overrides)
    return BacktestRecord(**base)


def _business_days_between(start: datetime, end: datetime) -> int:
    count = 0
    current = start.date()
    while current < end.date():
        current += timedelta(days=1)
        if current.weekday() < 5:
            count += 1
    return count


def test_embargo_is_counted_in_business_days():
    # Enough records that the validation partition survives a 5-business-day embargo.
    records = [_record(i) for i in range(120)]
    train, validation, test, summary = chronological_split(records, embargo_days=5)
    assert train and validation and test
    assert _business_days_between(max(r.timestamp for r in train), min(r.timestamp for r in validation)) >= 5
    assert _business_days_between(max(r.timestamp for r in validation), min(r.timestamp for r in test)) >= 5
    assert summary.duplicate_events_across_splits == 0


def test_integrity_excludes_prediction_before_event():
    stamp = datetime(2024, 1, 1, tzinfo=timezone.utc)
    bad = _record(0, timestamp=stamp, predicted_at=stamp - timedelta(days=1))
    clean, audit = audit_integrity([bad])
    assert clean == []
    assert audit["temporal_violations"] == 1
    assert audit["records_excluded"] == 1


def test_integrity_detects_future_bar_before_event():
    stamp = datetime(2024, 1, 1, tzinfo=timezone.utc)
    bad = _record(0, timestamp=stamp, future_at=stamp - timedelta(hours=1))
    clean, audit = audit_integrity([bad])
    assert clean == []
    assert audit["future_bar_before_event"] == 1


def test_integrity_detects_return_arithmetic_mismatch():
    stamp = datetime(2024, 1, 1, tzinfo=timezone.utc)
    bad = _record(0, timestamp=stamp, actual_return=0.05, stock_return=0.10, benchmark_return=0.02)
    clean, audit = audit_integrity([bad])
    assert clean == []
    assert audit["return_arithmetic_mismatches"] == 1

    good = _record(1, timestamp=stamp + timedelta(days=1), actual_return=0.08, stock_return=0.10, benchmark_return=0.02)
    clean_good, audit_good = audit_integrity([good])
    assert len(clean_good) == 1
    assert audit_good["return_arithmetic_mismatches"] == 0


def test_integrity_reports_duplicate_model_keys_but_keeps_rows():
    first = _record(0)
    duplicate = _record(0)
    clean, audit = audit_integrity([first, duplicate])
    assert audit["duplicate_model_keys"] == 1
    # Duplicates are disclosed; the split deduplicates by key.
    assert len(clean) == 2
