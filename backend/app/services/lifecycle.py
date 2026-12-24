"""Prediction lifecycle state machine.

Immutable fields (direction, probabilities, explanation, model version,
timestamps of creation) are never touched. Only lifecycle bookkeeping fields
advance: status, outcome/expiry/invalidation timestamps and reasons.

    PREDICTED -> WAITING_FOR_OUTCOME -> OUTCOME_AVAILABLE -> EVALUATED
        |                |                    |
        +----------------+--------------------+-> EXPIRED (justified)
                                              -> INVALIDATED (reason required)
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, ValidationFailure
from app.db.base import utcnow
from app.models.ai import Prediction, PredictionOutcome
from app.services.audit import record_audit

STATUSES = (
    "PREDICTED",
    "WAITING_FOR_OUTCOME",
    "OUTCOME_AVAILABLE",
    "EVALUATED",
    "EXPIRED",
    "INVALIDATED",
)
TERMINAL_STATUSES = {"EVALUATED", "EXPIRED", "INVALIDATED"}

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "PREDICTED": {"WAITING_FOR_OUTCOME", "OUTCOME_AVAILABLE", "EVALUATED", "EXPIRED", "INVALIDATED"},
    "WAITING_FOR_OUTCOME": {"OUTCOME_AVAILABLE", "EVALUATED", "EXPIRED", "INVALIDATED"},
    "OUTCOME_AVAILABLE": {"EVALUATED", "INVALIDATED"},
    "EVALUATED": set(),
    "EXPIRED": set(),
    "INVALIDATED": set(),
}

REASON_REQUIRED = {"EXPIRED", "INVALIDATED"}


class LifecycleService:
    def __init__(self, db: Session, settings: Settings | None = None):
        self.db = db
        self.settings = settings

    def transition(
        self,
        prediction: Prediction,
        new_status: str,
        *,
        reason: str | None = None,
        at: datetime | None = None,
    ) -> Prediction:
        current = prediction.status or "PREDICTED"
        if new_status not in STATUSES:
            raise ValidationFailure(f"Unknown prediction status: {new_status}")
        if new_status == current:
            return prediction  # idempotent no-op
        if new_status not in ALLOWED_TRANSITIONS.get(current, set()):
            raise ConflictError(
                f"Illegal prediction transition {current} -> {new_status}; predictions are immutable."
            )
        cleaned_reason = (reason or "").strip()
        if new_status in REASON_REQUIRED and not cleaned_reason:
            raise ValidationFailure(f"A reason is required to mark a prediction {new_status}.")

        stamp = at or utcnow()
        if new_status == "EXPIRED":
            prediction.expired_at = stamp
            prediction.expiry_reason = cleaned_reason
        elif new_status == "INVALIDATED":
            prediction.invalidated_at = stamp
            prediction.invalidation_reason = cleaned_reason
        elif new_status == "OUTCOME_AVAILABLE":
            prediction.outcome_available_at = stamp
        prediction.status = new_status
        return prediction

    def invalidate(
        self,
        prediction: Prediction,
        reason: str,
        *,
        actor: str = "user",
        ip_address: str | None = None,
    ) -> Prediction:
        if not (reason or "").strip():
            raise ValidationFailure("Invalidation requires a reason.")
        outcome = self.db.scalar(
            select(PredictionOutcome.id).where(PredictionOutcome.prediction_id == prediction.id)
        )
        if outcome is not None:
            raise ConflictError(
                "Cannot invalidate an evaluated prediction: its outcome is part of the research record."
            )
        self.transition(prediction, "INVALIDATED", reason=reason)
        record_audit(
            self.db,
            actor=actor,
            action="prediction.invalidate",
            entity_type="prediction",
            entity_id=prediction.id,
            detail={"reason": reason.strip()},
            ip_address=ip_address,
        )
        self.db.commit()
        return prediction

    def expire(self, prediction: Prediction, reason: str, *, at: datetime | None = None) -> Prediction:
        return self.transition(prediction, "EXPIRED", reason=reason, at=at)

    def mark_outcome_available(self, prediction: Prediction, *, at: datetime | None = None) -> Prediction:
        return self.transition(prediction, "OUTCOME_AVAILABLE", at=at)

    def mark_evaluated(self, prediction: Prediction) -> Prediction:
        return self.transition(prediction, "EVALUATED")
