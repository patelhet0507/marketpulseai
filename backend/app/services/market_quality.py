"""Market-data validation, auditable issues and quality summaries.

Principles:
- Impossible rows are rejected and preserved in ``price_data_issues`` with the
  original values and a reason - never silently dropped.
- Suspicious-but-possible rows (price jump, weekend timestamp, missing adjusted
  close) are stored with ``validation_status='SUSPECT'`` and quality flags.
- Missing prices are never filled with synthetic values.
- Providers are recorded per bar; Yahoo remains labelled delayed/unofficial.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import utcnow
from app.models.market import Exchange, Instrument, MarketCalendar, PriceBar, PriceDataIssue
from app.services.trading_calendar import TradingCalendar
from app.schemas.market import InstrumentQualityOut, MarketDataQualitySummary

JUMP_FLAG = "UNEXPECTED_PRICE_JUMP"
WEEKEND_FLAG = "WEEKEND_TIMESTAMP"
MISSING_ADJ_FLAG = "MISSING_ADJUSTED_CLOSE"
SYNTHETIC_FLAG = "SYNTHETIC_DEMO_BAR"


@dataclass(frozen=True)
class BarIssue:
    code: str
    severity: str  # REJECT | SUSPECT | INFO
    reason: str


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def exchange_timezone(db: Session, instrument: Instrument) -> ZoneInfo:
    exchange = db.get(Exchange, instrument.exchange_id) if instrument.exchange_id else None
    name = exchange.timezone if exchange else "UTC"
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("UTC")


def trading_date_for(timestamp: datetime, tz: ZoneInfo) -> date:
    return _aware(timestamp).astimezone(tz).date()


def assess_bar(
    *,
    open_: float,
    high: float,
    low: float,
    close: float,
    volume: float | None,
    adj_close: float | None,
    timestamp: datetime,
    trading_date: date,
    previous_close: float | None,
    jump_threshold: float,
    is_synthetic: bool = False,
    date_only_timestamp: bool = False,
    row_currency: str | None = None,
    instrument_currency: str | None = None,
    is_trading_session: bool | None = None,
) -> tuple[str, list[str], list[BarIssue]]:
    """Return (validation_status, quality_flags, issues).

    validation_status is VALID or SUSPECT; a REJECT issue means the caller must
    not insert the bar.
    """
    issues: list[BarIssue] = []
    flags: list[str] = []

    prices = [open_, high, low, close]
    if any(value is None or value <= 0 for value in prices):
        issues.append(BarIssue("NON_POSITIVE_PRICE", "REJECT", "OHLC values must be positive"))
    elif high < low or high < max(open_, close) or low > min(open_, close):
        issues.append(
            BarIssue("INVALID_OHLC_RANGE", "REJECT", "inconsistent OHLC range (need low <= open/close <= high)")
        )
    if volume is not None and volume < 0:
        issues.append(BarIssue("NEGATIVE_VOLUME", "REJECT", "volume cannot be negative"))
    if _aware(timestamp) > datetime.now(timezone.utc) + timedelta(days=1):
        issues.append(BarIssue("FUTURE_TIMESTAMP", "REJECT", "bar timestamp is in the future"))
    if row_currency and instrument_currency and row_currency.upper() != instrument_currency.upper():
        issues.append(
            BarIssue(
                "CURRENCY_MISMATCH",
                "REJECT",
                f"row currency {row_currency} != instrument currency {instrument_currency}",
            )
        )

    if trading_date.weekday() >= 5:
        flags.append(WEEKEND_FLAG)
        issues.append(
            BarIssue("WEEKEND_TIMESTAMP", "SUSPECT", "bar falls on a weekend in the exchange timezone")
        )
    elif is_trading_session is False:
        flags.append("NON_TRADING_SESSION")
        issues.append(
            BarIssue("NON_TRADING_SESSION", "SUSPECT", "bar date is marked non-trading in the stored exchange calendar")
        )
    if previous_close and previous_close > 0 and close > 0:
        move = abs(close / previous_close - 1)
        if move > jump_threshold:
            flags.append(JUMP_FLAG)
            issues.append(
                BarIssue(
                    "UNEXPECTED_PRICE_JUMP",
                    "SUSPECT",
                    f"close moved {move:.1%} versus the previous bar (threshold {jump_threshold:.0%}); verify corporate action",
                )
            )
    if adj_close is None:
        flags.append(MISSING_ADJ_FLAG)
    if is_synthetic:
        flags.append(SYNTHETIC_FLAG)
    if date_only_timestamp:
        flags.append("DATE_ONLY_TIMESTAMP")

    if any(issue.severity == "REJECT" for issue in issues):
        return "REJECTED", flags, issues
    if any(issue.severity == "SUSPECT" for issue in issues):
        return "SUSPECT", flags, issues
    return "VALID", flags, issues


def record_price_issue(
    db: Session,
    *,
    instrument_id: str,
    source: str,
    provider_timestamp: datetime | None,
    issue: BarIssue,
    row_data: dict,
    notify: bool = True,
) -> PriceDataIssue:
    record = PriceDataIssue(
        instrument_id=instrument_id,
        source=source[:64],
        provider_timestamp=provider_timestamp,
        issue_code=issue.code,
        severity=issue.severity,
        reason=issue.reason,
        row_data=row_data,
        resolved=False,
    )
    db.add(record)
    if notify and issue.severity in {"REJECT", "SUSPECT"}:
        # Batch repeated row-level issues to one alert per session and issue
        # class; the service applies the persistent per-user/day dedup key.
        notified = db.info.setdefault("marketpulse_notified_price_issues", set())
        notification_key = (instrument_id, issue.code, utcnow().date().isoformat())
        if notification_key not in notified:
            notified.add(notification_key)
            from app.core.config import get_settings
            from app.services.notifications import NotificationService

            NotificationService(db, get_settings()).on_data_quality_warning(
                instrument_id, issue.code, issue.severity, source
            )
    return record


def _instrument_quality(
    db: Session,
    instrument: Instrument,
    bars: list[PriceBar],
    issue_counts: dict[str, int],
    stale_after_days: int,
    now: datetime,
    calendar: TradingCalendar,
) -> InstrumentQualityOut:
    exchange = db.get(Exchange, instrument.exchange_id)
    if not bars:
        return InstrumentQualityOut(
            instrument_id=instrument.id,
            ticker=instrument.ticker,
            exchange=exchange.code if exchange else "?",
            bars=0,
            stale=True,
            freshness_seconds=None,
            open_issues=issue_counts.get(instrument.id, 0),
            sources={},
            calendar_basis="official_calendar" if calendar.uses_official_calendar else "weekday_fallback",
            calendar_fully_verified=False,
        )
    ordered = sorted(bars, key=lambda bar: _aware(bar.timestamp))
    last = _aware(ordered[-1].timestamp)
    first = _aware(ordered[0].timestamp)
    freshness = max(0.0, (now - last).total_seconds())
    stale = (now - last) > timedelta(days=stale_after_days)

    trading_dates = {
        (bar.trading_date or calendar.trading_date(bar)) for bar in ordered
    }
    first_day, last_day = min(trading_dates), max(trading_dates)
    expected_sessions: set[date] = set()
    cursor = first_day
    while cursor <= last_day:
        if calendar.is_session(cursor):
            expected_sessions.add(cursor)
        cursor += timedelta(days=1)
    observed_sessions = {day for day in trading_dates if calendar.is_session(day)}
    missing = len(expected_sessions - observed_sessions)
    calendar_verified = calendar.has_verified_coverage(first_day, last_day)
    calendar_basis = (
        "official_calendar" if calendar_verified else
        "explicit_plus_weekday_fallback" if calendar.has_explicit_calendar else
        "weekday_fallback"
    )

    source_counts: dict[str, int] = {}
    currencies = set()
    adjustments = set()
    for bar in ordered:
        source_counts[bar.source] = source_counts.get(bar.source, 0) + 1
        if bar.currency:
            currencies.add(bar.currency)
        adjustments.add(bar.adjustment_method or "unknown")

    return InstrumentQualityOut(
        instrument_id=instrument.id,
        ticker=instrument.ticker,
        exchange=exchange.code if exchange else "?",
        bars=len(ordered),
        first_bar_at=first,
        last_bar_at=last,
        freshness_seconds=round(freshness, 1),
        stale=stale,
        synthetic_bars=sum(1 for bar in ordered if bar.is_synthetic),
        suspect_bars=sum(1 for bar in ordered if bar.validation_status == "SUSPECT"),
        sources=source_counts,
        open_issues=issue_counts.get(instrument.id, 0),
        missing_business_days=missing,
        calendar_basis=calendar_basis,
        calendar_fully_verified=calendar_verified,
        currencies=sorted(currencies),
        adjustment_methods=sorted(adjustments),
    )


def market_quality_summary(db: Session, settings: Settings) -> MarketDataQualitySummary:
    now = datetime.now(timezone.utc)
    instruments = db.scalars(select(Instrument).where(Instrument.is_active.is_(True))).all()
    exchanges = {row.id: row for row in db.scalars(select(Exchange)).all()}
    calendar_rows = db.scalars(select(MarketCalendar)).all()
    calendar_by_exchange: dict[str, dict[date, MarketCalendar]] = {}
    for row in calendar_rows:
        calendar_by_exchange.setdefault(row.exchange_id, {})[row.calendar_date] = row
    bars = db.scalars(select(PriceBar)).all()
    by_instrument: dict[str, list[PriceBar]] = {}
    for bar in bars:
        by_instrument.setdefault(bar.instrument_id, []).append(bar)
    issue_rows = db.execute(
        select(PriceDataIssue.instrument_id, func.count())
        .where(PriceDataIssue.resolved.is_(False))
        .group_by(PriceDataIssue.instrument_id)
    ).all()
    issue_counts = {instrument_id: count for instrument_id, count in issue_rows}

    qualities = []
    for instrument in instruments:
        exchange = exchanges.get(instrument.exchange_id)
        session_rows = calendar_by_exchange.get(instrument.exchange_id, {})
        calendar = TradingCalendar(
            exchange_code=exchange.code if exchange else "UNKNOWN",
            timezone_name=exchange.timezone if exchange else "UTC",
            explicit_sessions={day: row.is_trading_day for day, row in session_rows.items()},
            session_rows=session_rows,
        )
        qualities.append(_instrument_quality(
            db, instrument, by_instrument.get(instrument.id, []), issue_counts,
            settings.price_stale_after_days, now, calendar,
        ))
    with_data = [quality for quality in qualities if quality.bars > 0]
    provider_mix: dict[str, int] = {}
    for bar in bars:
        provider_mix[bar.source] = provider_mix.get(bar.source, 0) + 1
    latest_bar = max((_aware(bar.timestamp) for bar in bars), default=None)

    return MarketDataQualitySummary(
        generated_at=now,
        stale_after_days=settings.price_stale_after_days,
        instruments_total=len(instruments),
        instruments_with_data=len(with_data),
        instruments_no_data=len(qualities) - len(with_data),
        instruments_stale=sum(1 for quality in with_data if quality.stale),
        total_bars=len(bars),
        suspect_bars=sum(1 for bar in bars if bar.validation_status == "SUSPECT"),
        synthetic_bars=sum(1 for bar in bars if bar.is_synthetic),
        open_issues=sum(issue_counts.values()),
        latest_bar_at=latest_bar,
        provider_mix=provider_mix,
        instruments=sorted(qualities, key=lambda quality: quality.ticker),
    )
