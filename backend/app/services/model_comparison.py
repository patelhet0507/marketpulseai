"""Fair, disclosure-first model comparison.

- Compares only the same horizon and the same test keys where possible.
- Marks unavailable/unregistered models NOT_AVAILABLE instead of inventing scores.
- Includes dummy reference baselines computed on the same keys.
- Never declares a winner from accuracy alone.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.registry import get_inference_model
from app.core.config import Settings
from app.models.ai import ModelRegistry, Prediction
from app.schemas.research import ComparisonRowOut, ModelComparisonOut
from app.services import metrics as M
from app.services.evaluation import EVAL_CLASSES, load_evaluation_records

# Model families that only appear when a real experiment registered them.
CANDIDATE_FAMILIES: list[tuple[str, tuple[str, ...]]] = [
    ("logistic_regression", ("logistic", "logreg")),
    ("random_forest", ("random_forest", "random forest", "rf-")),
    ("xgboost", ("xgboost", "xgb")),
]


def _adapter_availability(model: ModelRegistry) -> tuple[str, str | None]:
    if model.inference_key:
        try:
            adapter = get_inference_model(model.inference_key)
            available, reason = adapter.is_available()
            return ("AVAILABLE", None) if available else ("NOT_AVAILABLE", reason)
        except Exception as exc:  # unknown adapter key
            return "NOT_AVAILABLE", str(exc)
    return "AVAILABLE", "Research model registered from a worker/experiment"


def build_model_comparison(
    db: Session, settings: Settings, *, horizon: int = 3
) -> ModelComparisonOut:
    min_samples = settings.evaluation_min_samples
    records = [
        record
        for record in load_evaluation_records(db)
        if not record.is_synthetic and record.horizon == horizon
    ]
    models = db.scalars(select(ModelRegistry).order_by(ModelRegistry.name, ModelRegistry.version)).all()
    by_model: dict[str, list] = defaultdict(list)
    for record in records:
        by_model[record.model_id].append(record)

    keys_by_model = {
        model_id: {(r.event_id, r.instrument_id, r.horizon) for r in rows}
        for model_id, rows in by_model.items()
        if rows
    }
    common: set[tuple[str, str, int]] = (
        set.intersection(*keys_by_model.values()) if keys_by_model else set()
    )
    populations_identical = bool(keys_by_model) and len(
        {frozenset(keys) for keys in keys_by_model.values()}
    ) == 1

    prediction_counts = dict(
        db.execute(
            select(Prediction.model_id, func.count())
            .where(Prediction.horizon_days == horizon)
            .group_by(Prediction.model_id)
        ).all()
    )

    rows: list[ComparisonRowOut] = []
    for model in models:
        model_records = by_model.get(model.id, [])
        availability, reason = _adapter_availability(model)
        if not model_records:
            availability = "NOT_AVAILABLE"
            reason = reason or f"No evaluated predictions at horizon {horizon}d"
        common_records = [
            r for r in model_records if (r.event_id, r.instrument_id, r.horizon) in common
        ]
        evaluable = [r for r in common_records if r.predicted in EVAL_CLASSES and r.actual in EVAL_CLASSES]
        accuracy = balanced = brier = None
        status = "NOT_EVALUATED"
        if len(evaluable) >= min_samples:
            y_true = [r.actual for r in evaluable]
            y_pred = [r.predicted for r in evaluable]
            accuracy = M.accuracy(y_true, y_pred)
            balanced = M.balanced_accuracy(y_true, y_pred)
            brier = M.brier_score(y_true, [r.probs for r in evaluable])
            status = "EVALUATED"
        elif common_records:
            status = "INSUFFICIENT_DATA"
        if availability == "NOT_AVAILABLE":
            status = "MODEL_UNAVAILABLE"
        rows.append(
            ComparisonRowOut(
                model_id=model.id,
                model_name=model.name,
                model_version=model.version,
                availability=availability,  # type: ignore[arg-type]
                availability_reason=reason,
                predictions=int(prediction_counts.get(model.id, 0)),
                evaluated=len(model_records),
                common_evaluated=len(common_records),
                accuracy_common=accuracy,
                balanced_accuracy_common=balanced,
                brier_common=brier,
                horizons=sorted({r.horizon for r in by_model.get(model.id, [])}),
                status=status,  # type: ignore[arg-type]
                note=(
                    None
                    if populations_identical
                    else "This model's evaluated population differs from others; compare common_evaluated, not accuracy alone."
                ),
            )
        )

    registered_names = " ".join(model.name.lower() for model in models)
    for family, markers in CANDIDATE_FAMILIES:
        if any(marker in registered_names for marker in markers):
            continue
        rows.append(
            ComparisonRowOut(
                model_name=family,
                model_version="unregistered",
                availability="NOT_AVAILABLE",
                availability_reason="No registered model version or experiment record in this database.",
                status="MODEL_UNAVAILABLE",
            )
        )

    # Dummy reference baselines on exactly the common keys (not models).
    actual_by_key: dict[tuple[str, str, int], str] = {}
    for record in records:
        if record.actual in EVAL_CLASSES:
            actual_by_key.setdefault((record.event_id, record.instrument_id, record.horizon), record.actual)
    common_actuals = [actual_by_key[key] for key in common if key in actual_by_key]
    if common_actuals:
        majority = Counter(common_actuals).most_common(1)[0][0]
        for name, predicted in (
            (f"majority_class ({majority})", majority),
            ("always_neutral", "neutral"),
        ):
            hits = sum(1 for actual in common_actuals if actual == predicted)
            rows.append(
                ComparisonRowOut(
                    model_name=name,
                    model_version="reference",
                    role="REFERENCE",
                    availability="AVAILABLE",
                    evaluated=len(common_actuals),
                    common_evaluated=len(common_actuals),
                    accuracy_common=round(hits / len(common_actuals), 6),
                    brier_common=None,
                    horizons=[horizon],
                    status="EVALUATED",
                    note="Reference baseline only - not a trained or registered model.",
                )
            )

    return ModelComparisonOut(
        generated_at=datetime.now(timezone.utc),
        horizon_days=horizon,
        common_keys=len(common),
        populations_identical=populations_identical,
        rows=rows,
        disclaimer=(
            "Comparisons use the same horizon and common event/instrument keys where available. "
            "Accuracy alone does not declare a winner; check sample size, Brier score, calibration and "
            "whether the populations are identical."
        ),
    )
