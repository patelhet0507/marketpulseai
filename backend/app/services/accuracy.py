"""Accuracy tracker and model leaderboard built from evaluated predictions.

Only predictions with stored PredictionOutcome rows are counted. Synthetic
demo outcomes are reported separately and never blended into real metrics.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.ai import ModelRegistry, Prediction, PredictionOutcome
from app.models.events import NewsEvent
from app.models.market import Instrument
from app.schemas.predictions import AccuracySummary, LeaderboardRow
from app.services import metrics as M


@dataclass
class EvalRow:
    model_id: str
    model_name: str
    model_version: str
    horizon: int
    predicted: str
    probs: dict[str, float]
    actual: str
    expected_return: float | None
    actual_return: float | None
    country: str
    category: str
    is_synthetic: bool


def load_evaluated_rows(db: Session) -> list[EvalRow]:
    rows = db.execute(
        select(Prediction, PredictionOutcome, ModelRegistry, Instrument, NewsEvent)
        .join(PredictionOutcome, PredictionOutcome.prediction_id == Prediction.id)
        .join(ModelRegistry, ModelRegistry.id == Prediction.model_id)
        .join(Instrument, Instrument.id == Prediction.instrument_id)
        .join(NewsEvent, NewsEvent.id == Prediction.event_id)
    ).all()
    output: list[EvalRow] = []
    for prediction, outcome, model, instrument, event in rows:
        if outcome.outcome_label not in M.CLASSES:
            continue
        output.append(
            EvalRow(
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
                actual_return=outcome.abnormal_return,
                country=instrument.country or "UNKNOWN",
                category=event.event_category,
                is_synthetic=outcome.is_synthetic or prediction.is_synthetic,
            )
        )
    return output


def metrics_for_rows(rows: list[EvalRow]) -> dict:
    if not rows:
        return {"n": 0}
    y_true = [r.actual for r in rows]
    y_pred = [r.predicted if r.predicted in M.CLASSES else "neutral" for r in rows]
    probs = [r.probs for r in rows]
    bullish_precision, bullish_recall, bullish_f1 = M.binary_prf(y_true, y_pred, "bullish")
    brier = M.brier_score(y_true, probs)
    ece, _ = M.expected_calibration_error(y_true, probs)
    paired = [(r.actual_return, r.expected_return) for r in rows if r.actual_return is not None and r.expected_return is not None]
    mae = M.mae([a for a, _ in paired], [e for _, e in paired]) if paired else None
    return {
        "n": len(rows),
        "accuracy": M.accuracy(y_true, y_pred),
        "balanced_accuracy": M.balanced_accuracy(y_true, y_pred),
        "precision": bullish_precision,
        "recall": bullish_recall,
        "f1": bullish_f1,
        "brier_score": brier,
        "calibration_error": ece,
        "mae_abnormal_return": mae,
    }


def build_leaderboard(db: Session, horizon: int | None = None) -> list[LeaderboardRow]:
    rows = load_evaluated_rows(db)
    real = [r for r in rows if not r.is_synthetic]
    synthetic = [r for r in rows if r.is_synthetic]
    if horizon:
        real = [r for r in real if r.horizon == horizon]
        synthetic = [r for r in synthetic if r.horizon == horizon]

    grouped: dict[tuple[str, int], list[EvalRow]] = {}
    for row in real:
        grouped.setdefault((row.model_id, row.horizon), []).append(row)
    synthetic_counts: dict[tuple[str, int], int] = {}
    for row in synthetic:
        key = (row.model_id, row.horizon)
        synthetic_counts[key] = synthetic_counts.get(key, 0) + 1

    all_keys = set(grouped) | set(synthetic_counts)
    output: list[LeaderboardRow] = []
    for model_id, h in sorted(all_keys, key=lambda k: (k[1], k[0])):
        group = grouped.get((model_id, h), [])
        metrics = metrics_for_rows(group)
        name = group[0].model_name if group else next(
            (r.model_name for r in synthetic if r.model_id == model_id), "unknown"
        )
        version = group[0].model_version if group else next(
            (r.model_version for r in synthetic if r.model_id == model_id), "0"
        )
        note = None
        if not group and synthetic_counts.get((model_id, h)):
            note = "Only synthetic demo outcomes - no real evaluation."
        output.append(
            LeaderboardRow(
                model_id=model_id,
                model_name=name,
                model_version=version,
                horizon_days=h,
                predictions=len(group) + synthetic_counts.get((model_id, h), 0),
                evaluated=len(group),
                pending=0,
                accuracy=_round(metrics.get("accuracy")),
                balanced_accuracy=_round(metrics.get("balanced_accuracy")),
                precision=_round(metrics.get("precision")),
                recall=_round(metrics.get("recall")),
                f1=_round(metrics.get("f1")),
                brier_score=_round(metrics.get("brier_score")),
                calibration_error=_round(metrics.get("calibration_error")),
                mae_abnormal_return=_round(metrics.get("mae_abnormal_return")),
                synthetic_evaluated=synthetic_counts.get((model_id, h), 0),
                note=note,
            )
        )
    return output


def _round(value: float | None, ndigits: int = 6) -> float | None:
    return round(value, ndigits) if value is not None else None


def build_accuracy_summary(db: Session) -> AccuracySummary:
    rows = load_evaluated_rows(db)
    real = [r for r in rows if not r.is_synthetic]
    synthetic = [r for r in rows if r.is_synthetic]

    by_market: dict[str, dict] = {}
    for country in sorted({r.country for r in real}):
        metrics = metrics_for_rows([r for r in real if r.country == country])
        by_market[country] = {
            "evaluated": metrics["n"],
            "accuracy": _round(metrics.get("accuracy")),
            "balanced_accuracy": _round(metrics.get("balanced_accuracy")),
        }
    by_category: dict[str, dict] = {}
    for category in sorted({r.category for r in real}):
        metrics = metrics_for_rows([r for r in real if r.category == category])
        by_category[category] = {
            "evaluated": metrics["n"],
            "accuracy": _round(metrics.get("accuracy")),
            "brier_score": _round(metrics.get("brier_score")),
        }
    by_horizon: dict[str, dict] = {}
    for horizon in sorted({r.horizon for r in real}):
        metrics = metrics_for_rows([r for r in real if r.horizon == horizon])
        by_horizon[str(horizon)] = {
            "evaluated": metrics["n"],
            "accuracy": _round(metrics.get("accuracy")),
            "balanced_accuracy": _round(metrics.get("balanced_accuracy")),
            "brier_score": _round(metrics.get("brier_score")),
        }

    pending = 0
    from sqlalchemy import func

    pending = db.scalar(
        select(func.count()).select_from(Prediction).where(Prediction.status != "EVALUATED")
    ) or 0

    if real and synthetic:
        data_mode = "mixed"
    elif synthetic:
        data_mode = "demo"
    else:
        data_mode = "live"
    return AccuracySummary(
        models=build_leaderboard(db),
        by_market=by_market,
        by_event_category=by_category,
        by_horizon=by_horizon,
        evaluated_total=len(real),
        pending_total=int(pending),
        data_mode=data_mode,
    )
