"""Outcome maturity engine.

Decides whether enough future market data exists to evaluate a prediction.
It never fabricates prices and never evaluates before the required session.

- Horizons are counted in exchange trading sessions (weekends + configured
  holidays from ``market_calendars``).
- Missing bars keep the prediction WAITING_FOR_OUTCOME.
- Delisted/inactive instruments and predictions past their expiry get an
  explicitly justified terminal EXPIRED status.
- The engine is idempotent: it only advances non-terminal predictions and never
  creates outcomes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import utcnow
from app.models.ai import Prediction, PredictionOutcome
from app.models.events import NewsEvent
from app.models.market import Instrument, PriceBar
from app.services.lifecycle import LifecycleService
from app.services.trading_calendar import TradingCalendar


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@dataclass
class MaturityStats:
    examined: int = 0
    waiting: int = 0
    outcome_available: int = 0
    expired: int = 0
    skipped: int = 0
    reasons: dict[str, int] = field(default_factory=dict)

    def note(self, reason: str) -> None:
        self.reasons[reason] = self.reasons.get(reason, 0) + 1

    def as_dict(self) -> dict:
        return {
            "examined": self.examined,
            "waiting": self.waiting,
            "outcome_available": self.outcome_available,
            "expired": self.expired,
            "skipped": self.skipped,
            "reasons": self.reasons,
        }


class MaturityEngine:
    def __init__(self, db: Session, settings: Settings):
        self.db = db
        self.settings = settings
        self.lifecycle = LifecycleService(db, settings)

    def effective_expiry(self, prediction: Prediction) -> datetime:
        explicit = _aware(prediction.expires_at)
        if explicit is not None:
            return explicit
        return _aware(prediction.predicted_at) + timedelta(days=self.settings.prediction_expiry_days)  # type: ignore[operator]

    @staticmethod
    def _real_bars(db: Session, instrument_id: str) -> list[PriceBar]:
        return list(
            db.scalars(
                select(PriceBar)
                .where(
                    PriceBar.instrument_id == instrument_id,
                    PriceBar.interval == "1d",
                    PriceBar.is_synthetic.is_(False),
                )
                .order_by(PriceBar.timestamp)
            ).all()
        )

    def run(self, *, limit: int = 500, now: datetime | None = None, commit: bool = True) -> MaturityStats:
        now = now or utcnow()
        stats = MaturityStats()
        predictions = self.db.scalars(
            select(Prediction)
            .where(Prediction.status.in_(("PREDICTED", "WAITING_FOR_OUTCOME")))
            .order_by(Prediction.predicted_at)
            .limit(limit)
        ).all()

        for prediction in predictions:
            stats.examined += 1
            event = self.db.get(NewsEvent, prediction.event_id)
            instrument = self.db.get(Instrument, prediction.instrument_id)
            if event is None or instrument is None:
                self.lifecycle.expire(prediction, "Missing event or instrument record", at=now)
                stats.expired += 1
                stats.note("missing event or instrument")
                continue

            if instrument.status == "delisted":
                self.lifecycle.expire(prediction, "Instrument is delisted", at=now)
                stats.expired += 1
                stats.note("instrument delisted")
                continue

            if now > self.effective_expiry(prediction):
                self.lifecycle.expire(
                    prediction,
                    f"No complete outcome within {self.settings.prediction_expiry_days} days of the prediction",
                    at=now,
                )
                stats.expired += 1
                stats.note("expired without sufficient future data")
                continue

            existing_outcome = self.db.scalar(
                select(PredictionOutcome.id).where(PredictionOutcome.prediction_id == prediction.id)
            )
            if existing_outcome is not None:
                # Repair an inconsistent lifecycle without touching prediction fields.
                self.lifecycle.mark_evaluated(prediction)
                stats.skipped += 1
                stats.note("outcome already exists")
                continue

            calendar = TradingCalendar.for_instrument(self.db, instrument)
            bars = self._real_bars(self.db, instrument.id)
            if not bars:
                prediction.status = "WAITING_FOR_OUTCOME"
                stats.waiting += 1
                stats.note("no stored price bars")
                continue

            ref_idx = None
            published = _aware(event.published_at)
            for index, bar in enumerate(bars):
                if _aware(bar.timestamp) <= published:  # type: ignore[operator]
                    ref_idx = index
                else:
                    break
            if ref_idx is None:
                prediction.status = "WAITING_FOR_OUTCOME"
                stats.waiting += 1
                stats.note("no reference price bar at or before event")
                continue

            reference_bar = bars[ref_idx]
            reference_date = calendar.trading_date(reference_bar)
            target_date = calendar.add_sessions(reference_date, prediction.horizon_days)

            future_bar = next(
                (
                    bar
                    for bar in bars[ref_idx + 1:]
                    if calendar.trading_date(bar) >= target_date
                ),
                None,
            )
            if future_bar is None:
                prediction.status = "WAITING_FOR_OUTCOME"
                stats.waiting += 1
                stats.note(f"future session {target_date.isoformat()} not available")
                continue

            future_date = calendar.trading_date(future_bar)
            shift = len(calendar.sessions_between(target_date, future_date))
            if shift > self.settings.outcome_max_session_shift:
                prediction.status = "WAITING_FOR_OUTCOME"
                stats.waiting += 1
                stats.note(f"future bar {shift} sessions after target (possible suspension)")
                continue

            self.lifecycle.mark_outcome_available(prediction, at=future_bar.timestamp)
            stats.outcome_available += 1
            stats.note("outcome data available")

        if commit:
            self.db.commit()
        return stats
