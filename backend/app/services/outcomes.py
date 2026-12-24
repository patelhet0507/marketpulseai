"""Outcome calculation for immutable predictions.

Lifecycle:
    PREDICTED -> WAITING_FOR_OUTCOME -> OUTCOME_AVAILABLE -> EVALUATED
                                                          -> EXPIRED / INVALIDATED

Rules:
- Prediction fields are never modified; only lifecycle bookkeeping advances.
- Horizons are counted in exchange trading sessions (weekends + configured
  holidays). Missing bars keep the prediction waiting; never classify a
  missing outcome as neutral.
- Adjusted prices are used consistently within each comparison (both endpoints
  adjusted or both raw). Every number is traceable to stored bar IDs.
- Synthetic demo prices are refused unless explicitly allowed, and the
  resulting outcome is marked synthetic so it never enters real metrics.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, ValidationFailure
from app.db.base import utcnow
from app.models.ai import Prediction, PredictionOutcome
from app.models.events import NewsEvent
from app.models.market import Instrument, PriceBar
from app.services.lifecycle import LifecycleService
from app.services.trading_calendar import TradingCalendar

BENCHMARK_TICKERS = {
    "IN": ("^NSEI", "NIFTY 50", "NIFTYBEES"),
    "US": ("SPY", "^GSPC"),
    "GB": ("^FTSE", "ISF.L"),
    "JP": ("^N225",),
    "DE": ("^GDAXI",),
}
LABEL_THRESHOLD = 0.005  # 0.5% abnormal return separates bullish/bearish from neutral


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def find_benchmark(db: Session, instrument: Instrument) -> Instrument | None:
    """First active benchmark for the instrument's market with matching currency."""
    country = instrument.country or ""
    for ticker in BENCHMARK_TICKERS.get(country, ()):
        rows = db.scalars(
            select(Instrument).where(Instrument.ticker == ticker, Instrument.is_active.is_(True))
        ).all()
        for row in rows:
            if instrument.currency and row.currency and row.currency != instrument.currency:
                continue  # never mix currencies in an abnormal return
            return row
    return None


def _bars(db: Session, instrument_id: str) -> list[PriceBar]:
    return list(
        db.scalars(
            select(PriceBar)
            .where(
                PriceBar.instrument_id == instrument_id,
                PriceBar.interval == "1d",
                PriceBar.validation_status != "REJECTED",
            )
            .order_by(PriceBar.timestamp)
        ).all()
    )


def _reference_index(bars: list[PriceBar], at: datetime) -> int | None:
    """Last bar at or before ``at`` (never a future bar)."""
    idx: int | None = None
    at_aware = _aware(at)
    for i, bar in enumerate(bars):
        if _aware(bar.timestamp) <= at_aware:
            idx = i
        else:
            break
    return idx


def _bar_at_or_before(bars: list[PriceBar], at: datetime) -> PriceBar | None:
    idx = _reference_index(bars, at)
    return bars[idx] if idx is not None else None


def _label(abnormal: float | None, stock_return: float | None) -> str:
    value = abnormal if abnormal is not None else stock_return
    if value is None:
        return "unknown"  # never neutral for missing data
    if value > LABEL_THRESHOLD:
        return "bullish"
    if value < -LABEL_THRESHOLD:
        return "bearish"
    return "neutral"


def choose_price_method(reference: PriceBar, future: PriceBar) -> tuple[str, str | None]:
    """Consistent method for one comparison: adj_close only if both endpoints have it."""
    if reference.adj_close is not None and future.adj_close is not None:
        return "adj_close", None
    note = None
    if reference.adj_close is not None or future.adj_close is not None:
        note = "adjusted close incomplete at one endpoint; using raw close consistently"
    return "close", note


def _price(bar: PriceBar, method: str) -> float | None:
    return bar.adj_close if method == "adj_close" else bar.close


class OutcomeService:
    def __init__(self, db: Session, settings: Settings):
        self.db = db
        self.settings = settings
        self.lifecycle = LifecycleService(db, settings)

    def evaluate_prediction(
        self,
        prediction: Prediction,
        *,
        allow_synthetic: bool = False,
    ) -> PredictionOutcome:
        if prediction.status in {"INVALIDATED", "EXPIRED"}:
            raise ConflictError(f"Prediction is terminal ({prediction.status}) and cannot be evaluated.")

        existing = self.db.scalar(
            select(PredictionOutcome).where(PredictionOutcome.prediction_id == prediction.id)
        )
        if existing is not None:
            raise ConflictError(
                "Prediction already evaluated. Stored predictions and outcomes are immutable."
            )

        event = self.db.get(NewsEvent, prediction.event_id)
        instrument = self.db.get(Instrument, prediction.instrument_id)
        if event is None or instrument is None:
            raise NotFoundError("Prediction is missing its event or instrument")
        if instrument.status == "delisted":
            raise ValidationFailure("Instrument is delisted; the maturity engine will expire this prediction.")

        bars = _bars(self.db, instrument.id)
        if not bars:
            self._to_waiting(prediction)
            raise ValidationFailure("No stored price bars for this instrument; cannot evaluate")

        ref_idx = _reference_index(bars, event.published_at)
        if ref_idx is None:
            self._to_waiting(prediction)
            raise ValidationFailure("No price bar exists at or before the event time")

        calendar = TradingCalendar.for_instrument(self.db, instrument)
        reference_bar = bars[ref_idx]
        reference_date = calendar.trading_date(reference_bar)
        target_date = calendar.add_sessions(reference_date, prediction.horizon_days)
        future_bar = next(
            (bar for bar in bars[ref_idx + 1:] if calendar.trading_date(bar) >= target_date),
            None,
        )
        if future_bar is None:
            self._to_waiting(prediction)
            raise ValidationFailure(
                f"Outcome window not complete: target session {target_date.isoformat()} has no stored bar"
            )
        future_date = calendar.trading_date(future_bar)
        session_shift = len(calendar.sessions_between(target_date, future_date))
        if session_shift > self.settings.outcome_max_session_shift:
            self._to_waiting(prediction)
            raise ValidationFailure(
                f"Future bar is {session_shift} sessions after the target ({target_date.isoformat()}); "
                "possible suspension - refusing to shift the horizon silently"
            )

        window_bars = bars[ref_idx: bars.index(future_bar) + 1]
        # A single synthetic bar anywhere in the window taints the evaluation.
        if any(bar.is_synthetic for bar in window_bars) and not allow_synthetic:
            raise ValidationFailure(
                "Synthetic demo prices cannot be used for model evaluation. "
                "The outcome window contains at least one synthetic bar. "
                "Pass allow_synthetic only for demo-mode workflows."
            )

        stock_method, stock_method_note = choose_price_method(reference_bar, future_bar)
        reference_price = _price(reference_bar, stock_method)
        future_price = _price(future_bar, stock_method)
        stock_return = (
            (future_price - reference_price) / reference_price
            if reference_price and future_price is not None
            else None
        )

        benchmark = find_benchmark(self.db, instrument)
        benchmark_return = benchmark_reference = benchmark_future = None
        benchmark_method: str | None = None
        benchmark_alignment: str | None = None
        bench_ref = bench_future = None
        benchmark_note = "benchmark unavailable"
        if benchmark is not None:
            bench_bars = _bars(self.db, benchmark.id)
            bench_ref = _bar_at_or_before(bench_bars, reference_bar.timestamp)
            bench_future = _bar_at_or_before(bench_bars, future_bar.timestamp)
            if bench_ref and bench_future and bench_ref.id != bench_future.id:
                benchmark_method, _ = choose_price_method(bench_ref, bench_future)
                bench_ref_price = _price(bench_ref, benchmark_method)
                bench_fut_price = _price(bench_future, benchmark_method)
                if bench_ref_price and bench_fut_price is not None:
                    benchmark_reference = bench_ref_price
                    benchmark_future = bench_fut_price
                    benchmark_return = (bench_fut_price - bench_ref_price) / bench_ref_price
                    same_dates = (
                        calendar.trading_date(bench_ref) == reference_date
                        and calendar.trading_date(bench_future) == future_date
                    )
                    benchmark_alignment = "exact_session" if same_dates else "asof"
                    benchmark_note = (
                        f"benchmark {benchmark.ticker} aligned ({benchmark_alignment}) to stock sessions"
                    )
                    if benchmark_method != stock_method:
                        benchmark_note += (
                            f"; price methods differ (stock={stock_method}, benchmark={benchmark_method})"
                        )
            else:
                benchmark_note = f"benchmark {benchmark.ticker} has no matching reference/future bars"

        abnormal_return = None
        if stock_return is not None and benchmark_return is not None:
            abnormal_return = stock_return - benchmark_return
        elif stock_return is not None:
            benchmark_note += "; abnormal return unavailable, stock return used for label only"

        synthetic = any(bar.is_synthetic for bar in window_bars) or any(
            bar.is_synthetic for bar in (bench_ref, bench_future) if bar is not None
        )

        outcome = PredictionOutcome(
            prediction_id=prediction.id,
            reference_price=reference_price,
            future_price=future_price,
            benchmark_reference=benchmark_reference,
            benchmark_future=benchmark_future,
            stock_return=round(stock_return, 6) if stock_return is not None else None,
            benchmark_return=round(benchmark_return, 6) if benchmark_return is not None else None,
            abnormal_return=round(abnormal_return, 6) if abnormal_return is not None else None,
            outcome_label=_label(abnormal_return, stock_return),
            reference_at=reference_bar.timestamp,
            future_at=future_bar.timestamp,
            evaluated_at=utcnow(),
            price_source=",".join(sorted({reference_bar.source, future_bar.source})),
            is_synthetic=synthetic,
            horizon_days=prediction.horizon_days,
            reference_bar_id=reference_bar.id,
            future_bar_id=future_bar.id,
            benchmark_instrument_id=benchmark.id if benchmark else None,
            benchmark_reference_bar_id=bench_ref.id if bench_ref else None,
            benchmark_future_bar_id=bench_future.id if bench_future else None,
            stock_price_method=stock_method,
            benchmark_price_method=benchmark_method,
            benchmark_alignment=benchmark_alignment,
            outcome_available_at=future_bar.timestamp,
            notes={
                "benchmark": benchmark.ticker if benchmark else None,
                "benchmark_note": benchmark_note,
                "horizon_days": prediction.horizon_days,
                "label_threshold": LABEL_THRESHOLD,
                "reference_session": reference_date.isoformat(),
                "target_session": target_date.isoformat(),
                "future_session": future_date.isoformat(),
                "session_shift": session_shift,
                "first_reactable_session": calendar.next_session(calendar.local_date(event.published_at)).isoformat(),
                "exchange_calendar": calendar.exchange_code,
                "uses_official_calendar": calendar.uses_official_calendar,
                "stock_price_method_note": stock_method_note,
                "event_published_at": _aware(event.published_at).isoformat(),
                "event_first_seen_at": _aware(event.first_seen_at).isoformat() if event.first_seen_at else None,
            },
        )
        self.db.add(outcome)
        self.lifecycle.mark_evaluated(prediction)
        self.db.flush()
        from app.services.notifications import NotificationService

        NotificationService(self.db, self.settings).on_prediction_outcome(prediction, outcome)
        return outcome

    def _to_waiting(self, prediction: Prediction) -> None:
        if prediction.status in {"PREDICTED", "WAITING_FOR_OUTCOME"}:
            prediction.status = "WAITING_FOR_OUTCOME"
            self.db.flush()

    def evaluate_pending(self, *, limit: int = 100, allow_synthetic: bool = False) -> dict:
        predictions = self.db.scalars(
            select(Prediction)
            .where(Prediction.status.in_(("PREDICTED", "WAITING_FOR_OUTCOME", "OUTCOME_AVAILABLE")))
            .order_by(Prediction.predicted_at)
            .limit(limit)
        ).all()
        evaluated = waiting = failed = 0
        errors: list[str] = []
        for prediction in predictions:
            try:
                self.evaluate_prediction(prediction, allow_synthetic=allow_synthetic)
                evaluated += 1
            except ConflictError:
                continue
            except ValidationFailure as exc:
                if any(
                    marker in str(exc)
                    for marker in ("not complete", "No stored price", "No price bar", "sessions after")
                ):
                    waiting += 1
                else:
                    failed += 1
                    errors.append(f"{prediction.id[:8]}: {exc}")
            except Exception as exc:  # keep going
                failed += 1
                errors.append(f"{prediction.id[:8]}: {exc}")
        self.db.commit()
        return {"evaluated": evaluated, "waiting": waiting, "failed": failed, "errors": errors[:20]}
