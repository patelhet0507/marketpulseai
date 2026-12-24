"""Historical backtesting with a strict chronological protocol.

Protocol:
- records ordered by event timestamp (never random splits)
- 70% train / 15% validation / 15% test by default
- embargo gap between partitions to cover overlapping prediction horizons
- all records of one event stay in the same partition
- models are compared on exactly the same test events when possible

The backtest evaluates stored predictions against stored outcomes. It never
re-runs a model on future data, so no future price/news can leak into a
prediction. Synthetic demo outcomes are excluded from real evaluation and used
only when no real outcomes exist and demo mode is enabled.
"""

from __future__ import annotations

import platform
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import __version__
from app.core.config import Settings
from app.core.errors import ValidationFailure
from app.db.base import utcnow
from app.models.ai import ExperimentRun, ModelRegistry, Prediction, PredictionOutcome
from app.models.events import NewsEvent
from app.schemas.backtest import (
    BacktestRequest,
    BacktestResponse,
    MetricsBlock,
    ModelBacktestResult,
    SplitSummary,
)
from app.services import metrics as M

CLASSES = ("bullish", "bearish", "neutral")
PROTOCOL_VERSION = "research-validation-v1"


def _aware(value: datetime | None) -> datetime:
    if value is None:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _add_business_days(start: datetime, days: int) -> datetime:
    """Conservative embargo: skip weekends (exchange holidays are not modelled here)."""
    current = start
    added = 0
    while added < days:
        current += timedelta(days=1)
        if current.weekday() < 5:
            added += 1
    return current


@dataclass
class BacktestRecord:
    key: str
    event_id: str
    timestamp: datetime
    predicted: str
    probs: dict[str, float]
    actual: str
    expected_return: float | None
    actual_return: float | None
    model_id: str
    model_name: str
    model_version: str
    is_synthetic: bool
    predicted_at: datetime | None = None
    future_at: datetime | None = None
    stock_return: float | None = None
    benchmark_return: float | None = None


def chronological_split(
    records: list[BacktestRecord],
    *,
    train_ratio: float = 0.70,
    validation_ratio: float = 0.15,
    embargo_days: int = 5,
) -> tuple[list[BacktestRecord], list[BacktestRecord], list[BacktestRecord], SplitSummary]:
    """Pure, testable chronological split with event grouping and embargo."""
    if not records:
        raise ValidationFailure("No records to split")
    ordered = sorted(records, key=lambda r: (r.timestamp, r.key))
    # One record per prediction key.
    seen: set[str] = set()
    unique: list[BacktestRecord] = []
    for record in ordered:
        if record.key in seen:
            continue
        seen.add(record.key)
        unique.append(record)
    n = len(unique)
    if n < 3:
        raise ValidationFailure("At least 3 unique records are required")

    train_idx = max(1, min(int(n * train_ratio), n - 2))
    val_idx = max(train_idx + 1, min(int(n * (train_ratio + validation_ratio)), n - 1))
    cut1 = unique[train_idx].timestamp
    cut2 = unique[val_idx].timestamp
    # Embargo is counted in business days: overlapping forward windows can span
    # weekends, so a 5-calendar-day gap could be only 3 trading sessions.
    embargo_from_cut1 = _add_business_days(cut1, embargo_days)
    embargo_from_cut2 = _add_business_days(cut2, embargo_days)

    train = [r for r in unique if r.timestamp < cut1]
    validation = [r for r in unique if embargo_from_cut1 <= r.timestamp < cut2]
    test = [r for r in unique if r.timestamp >= embargo_from_cut2]

    # Event grouping: every record of an event goes to the earliest partition
    # in which that event appears, so one event can never straddle partitions.
    event_partition: dict[str, str] = {}
    for partition_name, partition in (("train", train), ("validation", validation), ("test", test)):
        for record in sorted(partition, key=lambda r: r.timestamp):
            event_partition.setdefault(record.event_id, partition_name)
    grouped = {"train": [], "validation": [], "test": []}
    for record in unique:
        target = event_partition.get(record.event_id)
        if target is None:
            continue  # inside an embargo window
        grouped[target].append(record)

    train, validation, test = grouped["train"], grouped["validation"], grouped["test"]
    if not train or not test:
        raise ValidationFailure(
            f"Split produced empty train ({len(train)}) or test ({len(test)}) set; "
            "need more historical outcomes"
        )

    event_sets = {
        "train": {r.event_id for r in train},
        "validation": {r.event_id for r in validation},
        "test": {r.event_id for r in test},
    }
    duplicates_across = (
        len(event_sets["train"] & event_sets["validation"])
        + len(event_sets["train"] & event_sets["test"])
        + len(event_sets["validation"] & event_sets["test"])
    )
    summary = SplitSummary(
        train=len(train),
        validation=len(validation),
        test=len(test),
        train_end=max(r.timestamp for r in train),
        validation_end=max(r.timestamp for r in validation) if validation else None,
        embargo_days=embargo_days,
        duplicate_events_across_splits=duplicates_across,
    )
    return train, validation, test, summary


def compute_metrics(records: list[BacktestRecord]) -> MetricsBlock:
    labelled = [r for r in records if r.actual in CLASSES]
    if not labelled:
        return MetricsBlock(n=0)
    y_true = [r.actual for r in labelled]
    y_pred = [r.predicted if r.predicted in CLASSES else "neutral" for r in labelled]
    prob_rows = [r.probs for r in labelled]

    bullish_precision, bullish_recall, bullish_f1 = M.binary_prf(y_true, y_pred, "bullish")
    brier = M.brier_score(y_true, prob_rows)
    ece, _ = M.expected_calibration_error(y_true, prob_rows)
    paired = [
        (r.actual_return, r.expected_return)
        for r in labelled
        if r.actual_return is not None and r.expected_return is not None
    ]
    mae = M.mae([a for a, _ in paired], [e for _, e in paired]) if paired else None
    fp = sum(1 for r in labelled if r.predicted in {"bullish", "bearish"} and r.actual != r.predicted)
    span_days = max(
        1.0,
        (_aware(max(r.timestamp for r in labelled)) - _aware(min(r.timestamp for r in labelled))).total_seconds()
        / 86400,
    )
    return MetricsBlock(
        n=len(labelled),
        accuracy=round(M.accuracy(y_true, y_pred), 6) if M.accuracy(y_true, y_pred) is not None else None,
        balanced_accuracy=(
            round(M.balanced_accuracy(y_true, y_pred), 6)
            if M.balanced_accuracy(y_true, y_pred) is not None
            else None
        ),
        precision=round(bullish_precision, 6) if bullish_precision is not None else None,
        recall=round(bullish_recall, 6) if bullish_recall is not None else None,
        f1=round(bullish_f1, 6) if bullish_f1 is not None else None,
        roc_auc=M.roc_auc_binary(y_true, [p.get("bullish", 0.0) for p in prob_rows]),
        pr_auc=M.pr_auc_binary(y_true, [p.get("bullish", 0.0) for p in prob_rows]),
        brier_score=round(brier, 6) if brier is not None else None,
        calibration_error=ece,
        mae_abnormal_return=round(mae, 6) if mae is not None else None,
        false_positives_per_day=round(fp / span_days, 4),
    )


def audit_integrity(records: list[BacktestRecord]) -> tuple[list[BacktestRecord], dict]:
    """Detect and exclude records that violate temporal or arithmetic invariants.

    Nothing is repaired: bad records are excluded and reported so the original
    prediction/outcome rows remain untouched for audit.
    """
    temporal: list[BacktestRecord] = []
    future_before_event: list[BacktestRecord] = []
    arithmetic: list[BacktestRecord] = []
    key_counts: dict[tuple[str, str], int] = {}
    for record in records:
        key_counts[(record.model_id, record.key)] = key_counts.get((record.model_id, record.key), 0) + 1
        if record.predicted_at and record.predicted_at < record.timestamp - timedelta(hours=1):
            temporal.append(record)
        if record.future_at and record.future_at <= record.timestamp:
            future_before_event.append(record)
        if (
            record.actual_return is not None
            and record.stock_return is not None
            and record.benchmark_return is not None
            and abs(record.actual_return - (record.stock_return - record.benchmark_return)) > 1e-6
        ):
            arithmetic.append(record)
    duplicates = {key: count for key, count in key_counts.items() if count > 1}
    bad = {(r.model_id, r.key) for r in temporal + future_before_event + arithmetic}
    clean = [r for r in records if (r.model_id, r.key) not in bad]
    audit = {
        "records_examined": len(records),
        "records_excluded": len(records) - len(clean),
        "temporal_violations": len(temporal),
        "future_bar_before_event": len(future_before_event),
        "return_arithmetic_mismatches": len(arithmetic),
        "duplicate_model_keys": len(duplicates),
        "checks": [
            "prediction timestamp must not precede its event",
            "outcome future bar must be after the event",
            "abnormal_return must equal stock_return - benchmark_return when both exist",
            "one prediction key per model",
        ],
    }
    return clean, audit


def _baseline_metrics(records: list[BacktestRecord], strategy: str) -> MetricsBlock:
    labelled = [r for r in records if r.actual in CLASSES]
    if not labelled:
        return MetricsBlock(n=0)
    counts = {c: sum(1 for r in labelled if r.actual == c) for c in CLASSES}
    majority = max(counts, key=counts.get)
    baseline_records = [
        BacktestRecord(
            key=r.key,
            event_id=r.event_id,
            timestamp=r.timestamp,
            predicted=majority if strategy == "majority" else "neutral",
            probs={"bullish": 1 / 3, "bearish": 1 / 3, "neutral": 1 / 3},
            actual=r.actual,
            expected_return=None,
            actual_return=r.actual_return,
            model_id="baseline",
            model_name=strategy,
            model_version="0",
            is_synthetic=r.is_synthetic,
        )
        for r in labelled
    ]
    return compute_metrics(baseline_records)


class BacktestService:
    def __init__(self, db: Session, settings: Settings):
        self.db = db
        self.settings = settings

    def _load_records(self, horizon: int, model_ids: list[str] | None) -> tuple[list[BacktestRecord], str]:
        query = (
            select(Prediction, PredictionOutcome, ModelRegistry, NewsEvent)
            .join(PredictionOutcome, PredictionOutcome.prediction_id == Prediction.id)
            .join(ModelRegistry, ModelRegistry.id == Prediction.model_id)
            .join(NewsEvent, NewsEvent.id == Prediction.event_id)
            .where(Prediction.horizon_days == horizon)
        )
        if model_ids:
            query = query.where(Prediction.model_id.in_(model_ids))
        rows = self.db.execute(query).all()
        real: list[BacktestRecord] = []
        synthetic: list[BacktestRecord] = []
        for prediction, outcome, model, event in rows:
            if outcome.outcome_label not in CLASSES:
                continue
            record = BacktestRecord(
                key=f"{prediction.event_id}|{prediction.instrument_id}|{prediction.horizon_days}",
                event_id=prediction.event_id,
                timestamp=_aware(event.published_at),
                predicted=prediction.direction,
                probs={
                    "bullish": prediction.p_bullish,
                    "bearish": prediction.p_bearish,
                    "neutral": prediction.p_neutral,
                },
                actual=outcome.outcome_label,
                expected_return=prediction.expected_abnormal_return,
                actual_return=outcome.abnormal_return,
                model_id=model.id,
                model_name=model.name,
                model_version=model.version,
                is_synthetic=outcome.is_synthetic or prediction.is_synthetic,
                predicted_at=_aware(prediction.predicted_at),
                future_at=_aware(outcome.future_at) if outcome.future_at else None,
                stock_return=outcome.stock_return,
                benchmark_return=outcome.benchmark_return,
            )
            (synthetic if record.is_synthetic else real).append(record)
        if real:
            return real, "live"
        if self.settings.demo_mode and synthetic:
            return synthetic, "demo"
        return [], "live"

    def run(self, request: BacktestRequest) -> BacktestResponse:
        records, data_mode = self._load_records(request.horizon_days, request.model_ids)
        records, integrity = audit_integrity(records)
        if len(records) < request.min_events:
            raise ValidationFailure(
                f"Only {len(records)} valid evaluated prediction(s) available for horizon "
                f"{request.horizon_days}; need at least {request.min_events}. "
                f"Integrity exclusions: {integrity['records_excluded']}. "
                "Outcomes must be evaluated first (real prices only)."
            )

        # Compare models on identical test events: keep keys present for all models.
        by_model: dict[str, list[BacktestRecord]] = {}
        for record in records:
            by_model.setdefault(record.model_id, []).append(record)
        common_keys: set[str] | None = None
        for model_records in by_model.values():
            keys = {r.key for r in model_records}
            common_keys = keys if common_keys is None else common_keys & keys
        comparison_note = None
        if common_keys:
            records = [r for r in records if r.key in common_keys]
        else:
            comparison_note = "No common test events across models; each model evaluated on its own records."

        train, validation, test, split = self._split(records, request)
        if split.duplicate_events_across_splits:
            raise ValidationFailure("Event leakage detected across train/validation/test partitions")

        model_results: list[ModelBacktestResult] = []
        for model_id, model_records in sorted(by_model.items()):
            model_test = [r for r in test if r.model_id == model_id]
            if not model_test:
                continue
            metrics = compute_metrics(model_test)
            notes = [comparison_note] if comparison_note else []
            abstentions = sum(1 for r in model_test if r.predicted == "uncertain")
            if abstentions:
                notes.append(
                    f"{abstentions} abstention(s) ('uncertain') counted as incorrect for accuracy, not silently dropped."
                )
            _, calibration_bins = M.expected_calibration_error(
                [r.actual for r in model_test], [r.probs for r in model_test]
            )
            model_results.append(
                ModelBacktestResult(
                    model_id=model_id,
                    model_name=model_records[0].model_name,
                    model_version=model_records[0].model_version,
                    metrics=metrics,
                    baselines={
                        "majority_class": _baseline_metrics(model_test, "majority"),
                        "always_neutral": _baseline_metrics(model_test, "neutral"),
                    },
                    calibration_bins=calibration_bins,
                    notes=notes,
                )
            )

        event_times = [r.timestamp for r in records]
        experiment = ExperimentRun(
            name=f"backtest-h{request.horizon_days}",
            status="completed",
            notebook="08_historical_backtesting.ipynb",
            params=request.model_dump(),
            metrics={
                "models": [m.model_dump() for m in model_results],
                "split": split.model_dump(),
                "data_mode": data_mode,
                "integrity": integrity,
                "protocol_version": PROTOCOL_VERSION,
            },
            notes="Chronological backtest over stored predictions/outcomes. Directional accuracy is not profitability.",
            started_at=utcnow(),
            finished_at=utcnow(),
            dataset_version="stored-predictions-outcomes",
            dataset_start=min(event_times) if event_times else None,
            dataset_end=max(event_times) if event_times else None,
            feature_config={
                "source": "immutable prediction snapshots",
                "future_prices_used_for_features": False,
            },
            target_definition=(
                "Benchmark-adjusted abnormal return at the horizon: bullish > +0.5%, "
                "bearish < -0.5%, otherwise neutral."
            ),
            horizon_days=request.horizon_days,
            split_methodology="chronological 70/15/15, event-grouped, business-day embargo",
            embargo_config={
                "embargo_days": request.embargo_days,
                "counted_as": "business days (weekends skipped; exchange holidays not applied in the pure split)",
            },
            sample_sizes={
                "records": len(records),
                "train": len(train),
                "validation": len(validation),
                "test": len(test),
                "per_model_test": {
                    name: sum(1 for r in test if r.model_id == model_id)
                    for model_id, rows in by_model.items()
                    for name in [rows[0].model_name]
                },
            },
            runtime_environment={
                "python": platform.python_version(),
                "platform": platform.platform(),
                "marketpulse_version": __version__,
            },
            protocol_version=PROTOCOL_VERSION,
        )
        self.db.add(experiment)
        self.db.commit()

        return BacktestResponse(
            run_id=experiment.id,
            horizon_days=request.horizon_days,
            split=split,
            models=model_results,
            events_total=len(records),
            events_evaluated=len(test),
            created_at=experiment.created_at,
            data_mode=data_mode,
            protocol_version=PROTOCOL_VERSION,
            integrity=integrity,
            limitations=[
                "Survivorship bias: the current instrument master may not include delisted historical companies.",
                "News revisions after publication are only partially detectable via content hashing.",
                "Embargo uses business days; exchange holidays are not applied in this pure split.",
                "Predictions are assumed to be created at/after their event; violations are excluded, not repaired.",
                "Transaction costs and slippage are not modelled; directional accuracy is not profitability.",
            ],
            disclaimer=(
                "Metrics use stored, immutable predictions evaluated against benchmark-adjusted returns. "
                "High directional accuracy does not imply profitability; transaction costs, slippage and "
                "survivorship bias are not modelled."
            ),
        )

    def _split(self, records: list[BacktestRecord], request: BacktestRequest):
        return chronological_split(
            records,
            train_ratio=request.train_ratio,
            validation_ratio=request.validation_ratio,
            embargo_days=request.embargo_days,
        )
