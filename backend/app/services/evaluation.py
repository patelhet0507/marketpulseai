"""Evidence-based prediction evaluation.

Only stored, immutable predictions with stored outcomes are used. Synthetic
demo outcomes are counted separately and excluded from every metric. Metrics
are never computed on groups below the configured minimum sample size.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.ai import ModelRegistry, Prediction, PredictionOutcome
from app.models.events import NewsEvent
from app.models.market import Instrument
from app.schemas.research import (
    BreakdownRowOut,
    CalibrationBinOut,
    ConfusionMatrixOut,
    DatasetCoverageOut,
    DirectionMetricsOut,
    EvaluationWindowOut,
    LifecycleSummaryOut,
    ModelEvaluationOut,
    OperationalMetricsOut,
    ResearchEvaluationOut,
    ReturnMetricsOut,
)
from app.services import metrics as M
from app.services.market_quality import market_quality_summary
from app.services.outcomes import BENCHMARK_TICKERS

EVAL_CLASSES = ("bearish", "neutral", "bullish")
ABSTAIN = "uncertain"
WAITING_STATUSES = ("PREDICTED", "WAITING_FOR_OUTCOME", "OUTCOME_AVAILABLE")
TERMINAL_STATUSES = ("EVALUATED", "EXPIRED", "INVALIDATED")
QUANTILES = (0.1, 0.25, 0.5, 0.75, 0.9)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@dataclass
class EvaluationRecord:
    prediction_id: str
    event_id: str
    instrument_id: str
    model_id: str
    model_name: str
    model_version: str
    horizon: int
    predicted: str
    probs: dict[str, float]
    actual: str
    expected_return: float | None
    actual_abnormal: float | None
    stock_return: float | None
    benchmark_return: float | None
    impact: str
    event_published_at: datetime | None
    predicted_at: datetime | None
    evaluated_at: datetime | None
    sector: str
    country: str
    category: str
    is_synthetic: bool


def load_evaluation_records(db: Session) -> list[EvaluationRecord]:
    rows = db.execute(
        select(Prediction, PredictionOutcome, ModelRegistry, Instrument, NewsEvent)
        .join(PredictionOutcome, PredictionOutcome.prediction_id == Prediction.id)
        .join(ModelRegistry, ModelRegistry.id == Prediction.model_id)
        .join(Instrument, Instrument.id == Prediction.instrument_id)
        .join(NewsEvent, NewsEvent.id == Prediction.event_id)
    ).all()
    records: list[EvaluationRecord] = []
    for prediction, outcome, model, instrument, event in rows:
        records.append(
            EvaluationRecord(
                prediction_id=prediction.id,
                event_id=prediction.event_id,
                instrument_id=prediction.instrument_id,
                model_id=model.id,
                model_name=model.name,
                model_version=model.version,
                horizon=prediction.horizon_days,
                predicted=prediction.direction,
                probs={
                    "bullish": prediction.p_bullish,
                    "bearish": prediction.p_bearish,
                    "neutral": prediction.p_neutral,
                },
                actual=outcome.outcome_label,
                expected_return=prediction.expected_abnormal_return,
                actual_abnormal=outcome.abnormal_return,
                stock_return=outcome.stock_return,
                benchmark_return=outcome.benchmark_return,
                impact=prediction.impact_category,
                event_published_at=_aware(event.published_at),
                predicted_at=_aware(prediction.predicted_at),
                evaluated_at=_aware(outcome.evaluated_at),
                sector=instrument.sector or "Unclassified",
                country=instrument.country or "UNKNOWN",
                category=event.event_category,
                is_synthetic=outcome.is_synthetic or prediction.is_synthetic,
            )
        )
    return records


def _quantile_dict(values: list[float], qs=QUANTILES) -> dict[str, float]:
    if not values:
        return {}
    array = np.asarray(values, dtype=float)
    return {f"p{int(q * 100)}": round(float(np.quantile(array, q)), 6) for q in qs}


def direction_metrics(records: list[EvaluationRecord], min_samples: int) -> DirectionMetricsOut:
    known = [r for r in records if r.actual in EVAL_CLASSES]
    n = len(known)
    abstentions = sum(1 for r in known if r.predicted == ABSTAIN)
    evaluable = [r for r in known if r.predicted in EVAL_CLASSES]
    n_eval = len(evaluable)
    base = DirectionMetricsOut(
        status="NOT_EVALUATED",
        n=n,
        evaluable=n_eval,
        abstentions=abstentions,
        coverage=round(n_eval / n, 6) if n else None,
    )
    if n == 0:
        return base
    correct_all = sum(1 for r in known if r.predicted == r.actual)
    base.accuracy_conservative = round(correct_all / n, 6)
    if n_eval < min_samples:
        base.status = "INSUFFICIENT_DATA"
        return base

    y_true = [r.actual for r in evaluable]
    y_pred = [r.predicted for r in evaluable]
    prob_rows = [r.probs for r in evaluable]
    precision, recall, f1 = M.binary_prf(y_true, y_pred, "bullish")
    ece, bins = M.expected_calibration_error(y_true, prob_rows)
    matrix = M.confusion_matrix(y_true, y_pred)
    labels = list(M.CLASSES)

    return DirectionMetricsOut(
        status="EVALUATED",
        n=n,
        evaluable=n_eval,
        abstentions=abstentions,
        coverage=round(n_eval / n, 6),
        accuracy=M.accuracy(y_true, y_pred),
        accuracy_conservative=round(correct_all / n, 6),
        balanced_accuracy=M.balanced_accuracy(y_true, y_pred),
        precision=precision,
        recall=recall,
        f1=f1,
        roc_auc=M.roc_auc_binary(y_true, [p["bullish"] for p in prob_rows]),
        pr_auc=M.pr_auc_binary(y_true, [p["bullish"] for p in prob_rows]),
        brier_score=M.brier_score(y_true, prob_rows),
        calibration_error=ece,
        confusion=ConfusionMatrixOut(
            labels=labels, matrix=[[matrix[a][b] for b in labels] for a in labels]
        ),
        calibration_bins=[CalibrationBinOut(**row) for row in bins],
    )


def return_metrics(records: list[EvaluationRecord], min_samples: int) -> ReturnMetricsOut:
    realized = [r.actual_abnormal for r in records if r.actual_abnormal is not None]
    pairs = [
        (r.expected_return, r.actual_abnormal)
        for r in records
        if r.expected_return is not None and r.actual_abnormal is not None
    ]
    if not realized and not pairs:
        return ReturnMetricsOut(status="NOT_EVALUATED")

    mean_return = float(np.mean(realized)) if realized else None
    median_return = float(np.median(realized)) if realized else None
    base = ReturnMetricsOut(
        status="NOT_EVALUATED",
        n=len(pairs),
        mean_abnormal_return=round(mean_return, 6) if mean_return is not None else None,
        median_abnormal_return=round(median_return, 6) if median_return is not None else None,
    )
    if len(pairs) < min_samples:
        base.status = "INSUFFICIENT_DATA"
        return base

    expected = np.asarray([p[0] for p in pairs], dtype=float)
    actual = np.asarray([p[1] for p in pairs], dtype=float)
    errors = actual - expected
    absolute = np.abs(errors)
    return ReturnMetricsOut(
        status="EVALUATED",
        n=len(pairs),
        mae=round(float(np.mean(absolute)), 6),
        rmse=round(float(math.sqrt(np.mean(errors**2))), 6),
        mean_abnormal_return=round(mean_return, 6) if mean_return is not None else None,
        median_abnormal_return=round(median_return, 6) if median_return is not None else None,
        error_quantiles=_quantile_dict(errors.tolist()),
        absolute_error_quantiles=_quantile_dict(absolute.tolist()),
    )


def operational_metrics(
    records: list[EvaluationRecord],
    *,
    awaiting: int = 0,
    expired: int = 0,
    invalidated: int = 0,
    excluded_synthetic: int = 0,
) -> OperationalMetricsOut:
    known = [r for r in records if r.actual in EVAL_CLASSES]
    non_bullish = [r for r in known if r.actual != "bullish"]
    false_positives = sum(1 for r in non_bullish if r.predicted == "bullish")
    bullish_actual = [r for r in known if r.actual == "bullish"]
    false_negatives = sum(1 for r in bullish_actual if r.predicted != "bullish")
    high_impact = [
        r for r in known if r.impact in {"high", "critical"} and r.predicted in EVAL_CLASSES
    ]
    high_correct = sum(1 for r in high_impact if r.predicted == r.actual)
    exclusion_reasons: dict[str, int] = {}
    if excluded_synthetic:
        exclusion_reasons["synthetic_demo"] = excluded_synthetic
    if expired:
        exclusion_reasons["expired"] = expired
    if invalidated:
        exclusion_reasons["invalidated"] = invalidated
    if awaiting:
        exclusion_reasons["awaiting_outcome"] = awaiting
    return OperationalMetricsOut(
        evaluated_predictions=len(records),
        awaiting_outcomes=awaiting,
        expired=expired,
        invalidated=invalidated,
        excluded_synthetic=excluded_synthetic,
        exclusion_reasons=exclusion_reasons,
        false_positive_rate=round(false_positives / len(non_bullish), 6) if non_bullish else None,
        false_positive_n=false_positives,
        false_negative_rate=round(false_negatives / len(bullish_actual), 6) if bullish_actual else None,
        false_negative_n=false_negatives,
        high_impact_precision=round(high_correct / len(high_impact), 6) if high_impact else None,
        high_impact_n=len(high_impact),
    )


def _window(records: list[EvaluationRecord]) -> EvaluationWindowOut:
    event_times = [r.event_published_at for r in records if r.event_published_at]
    eval_times = [r.evaluated_at for r in records if r.evaluated_at]
    return EvaluationWindowOut(
        event_start=min(event_times) if event_times else None,
        event_end=max(event_times) if event_times else None,
        evaluated_start=min(eval_times) if eval_times else None,
        evaluated_end=max(eval_times) if eval_times else None,
    )


def _model_status(direction: DirectionMetricsOut, returns: ReturnMetricsOut) -> str:
    if direction.status == "NOT_EVALUATED":
        return "NOT_EVALUATED"
    if direction.status == "INSUFFICIENT_DATA":
        return "INSUFFICIENT_DATA"
    if direction.status == "EVALUATED" and returns.status == "EVALUATED":
        return "EVALUATED"
    if direction.status == "EVALUATED":
        return "PARTIALLY_EVALUATED"
    return direction.status


def _breakdown(records: list[EvaluationRecord], key_fn, min_samples: int) -> list[BreakdownRowOut]:
    groups: dict[str, list[EvaluationRecord]] = defaultdict(list)
    for record in records:
        groups[str(key_fn(record) or "unknown")].append(record)
    rows: list[BreakdownRowOut] = []
    for group, items in sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        known = [r for r in items if r.actual in EVAL_CLASSES and r.predicted in EVAL_CLASSES]
        n = len(known)
        if n == 0:
            rows.append(BreakdownRowOut(group=group, n=0, status="NOT_EVALUATED"))
            continue
        if n < min_samples:
            rows.append(BreakdownRowOut(group=group, n=n, status="INSUFFICIENT_DATA"))
            continue
        y_true = [r.actual for r in known]
        y_pred = [r.predicted for r in known]
        rows.append(
            BreakdownRowOut(
                group=group,
                n=n,
                status="EVALUATED",
                accuracy=M.accuracy(y_true, y_pred),
                balanced_accuracy=M.balanced_accuracy(y_true, y_pred),
                brier_score=M.brier_score(y_true, [r.probs for r in known]),
            )
        )
    return rows


def build_lifecycle_summary(db: Session) -> LifecycleSummaryOut:
    rows = dict(db.execute(select(Prediction.status, func.count()).group_by(Prediction.status)).all())
    earliest = db.scalar(select(func.min(Prediction.predicted_at)))
    latest = db.scalar(select(func.max(Prediction.predicted_at)))
    return LifecycleSummaryOut(
        total=sum(rows.values()),
        by_status={str(key): int(value) for key, value in rows.items()},
        predicted=rows.get("PREDICTED", 0),
        waiting=rows.get("WAITING_FOR_OUTCOME", 0),
        outcome_available=rows.get("OUTCOME_AVAILABLE", 0),
        evaluated=rows.get("EVALUATED", 0),
        expired=rows.get("EXPIRED", 0),
        invalidated=rows.get("INVALIDATED", 0),
        earliest_predicted_at=_aware(earliest),
        latest_predicted_at=_aware(latest),
        notes=[
            "Statuses advance only through the lifecycle state machine; prediction fields never change.",
            "EXPIRED and INVALIDATED are terminal and keep their reason.",
        ],
    )


def build_evaluation(db: Session, settings: Settings) -> ResearchEvaluationOut:
    min_samples = settings.evaluation_min_samples
    all_records = load_evaluation_records(db)
    synthetic = [r for r in all_records if r.is_synthetic]
    real = [r for r in all_records if not r.is_synthetic]

    # Per-model lifecycle counts for operational reporting.
    model_status_counts: dict[str, Counter] = defaultdict(Counter)
    for model_id, status, count in db.execute(
        select(Prediction.model_id, Prediction.status, func.count()).group_by(
            Prediction.model_id, Prediction.status
        )
    ).all():
        model_status_counts[model_id][status] += count
    synthetic_by_model = Counter(r.model_id for r in synthetic)

    grouped: dict[tuple[str, str, str, int], list[EvaluationRecord]] = defaultdict(list)
    for record in real:
        grouped[(record.model_id, record.model_name, record.model_version, record.horizon)].append(record)

    models: list[ModelEvaluationOut] = []
    status_summary: Counter = Counter()
    for (model_id, model_name, model_version, horizon), records in sorted(
        grouped.items(), key=lambda pair: (pair[0][1], pair[0][3])
    ):
        direction = direction_metrics(records, min_samples)
        returns = return_metrics(records, min_samples)
        counts = model_status_counts.get(model_id, Counter())
        awaiting = sum(counts.get(status, 0) for status in WAITING_STATUSES)
        operational = operational_metrics(
            records,
            awaiting=awaiting,
            expired=counts.get("EXPIRED", 0),
            invalidated=counts.get("INVALIDATED", 0),
            excluded_synthetic=synthetic_by_model.get(model_id, 0),
        )
        status = _model_status(direction, returns)
        status_summary[status] += 1
        notes: list[str] = []
        if direction.n < min_samples:
            notes.append(f"Insufficient sample: {direction.n} < minimum {min_samples}.")
        if direction.abstentions:
            notes.append(
                f"{direction.abstentions} abstention(s): accuracy is conditional on non-abstention; "
                "conservative accuracy counts them as errors."
            )
        if not any(r.probs for r in records):
            notes.append("No probability outputs available.")
        notes.append("Probabilities are uncalibrated unless the prediction is marked calibrated.")
        models.append(
            ModelEvaluationOut(
                model_id=model_id,
                model_name=model_name,
                model_version=model_version,
                horizon_days=horizon,
                status=status,  # type: ignore[arg-type]
                direction=direction,
                returns=returns,
                operational=operational,
                window=_window(records),
                notes=notes,
            )
        )

    quality = market_quality_summary(db, settings)
    benchmark_tickers = {ticker for group in BENCHMARK_TICKERS.values() for ticker in group}
    present_benchmarks = db.scalars(
        select(Instrument.ticker).where(Instrument.ticker.in_(benchmark_tickers))
    ).all()
    coverage = DatasetCoverageOut(
        instruments_total=quality.instruments_total,
        instruments_with_prices=quality.instruments_with_data,
        benchmark_instruments=sorted(present_benchmarks),
        horizons_with_outcomes=sorted({r.horizon for r in real}),
        predictions_total=db.scalar(select(func.count()).select_from(Prediction)) or 0,
        predictions_evaluated=db.scalar(
            select(func.count()).select_from(Prediction).where(Prediction.status == "EVALUATED")
        ) or 0,
        predictions_waiting=db.scalar(
            select(func.count()).select_from(Prediction).where(Prediction.status.in_(WAITING_STATUSES))
        ) or 0,
        predictions_expired=db.scalar(
            select(func.count()).select_from(Prediction).where(Prediction.status == "EXPIRED")
        ) or 0,
        predictions_invalidated=db.scalar(
            select(func.count()).select_from(Prediction).where(Prediction.status == "INVALIDATED")
        ) or 0,
        synthetic_predictions=db.scalar(
            select(func.count()).select_from(Prediction).where(Prediction.is_synthetic.is_(True))
        ) or 0,
        min_samples=min_samples,
    )

    if real and synthetic:
        data_mode = "mixed"
    elif synthetic:
        data_mode = "demo"
    else:
        data_mode = "live"

    notes = [
        f"Minimum sample size per metric group: {min_samples}.",
        "Synthetic demo outcomes are excluded from all real metrics.",
        "High directional accuracy does not imply profitability.",
    ]
    if not real:
        notes.append("No real evaluated predictions yet - metrics are intentionally absent.")
    if not quality.instruments_with_data:
        notes.append("No stored price bars: outcomes cannot mature until prices exist.")

    return ResearchEvaluationOut(
        generated_at=datetime.now(timezone.utc),
        data_mode=data_mode,
        min_samples=min_samples,
        models=models,
        by_market=_breakdown(real, lambda r: r.country, min_samples),
        by_sector=_breakdown(real, lambda r: r.sector, min_samples),
        by_event_category=_breakdown(real, lambda r: r.category, min_samples),
        by_horizon=_breakdown(real, lambda r: f"{r.horizon}d", min_samples),
        status_summary=dict(status_summary),
        coverage=coverage,
        window=_window(real),
        notes=notes,
        disclaimer=(
            "Every number is computed from stored predictions and stored outcomes with the sample "
            "size shown. Groups below the minimum sample size are marked INSUFFICIENT_DATA. "
            "Directional accuracy is not profitability."
        ),
    )
