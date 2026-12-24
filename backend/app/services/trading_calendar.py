"""Exchange trading calendars with an explicit, documented fallback.

Official sessions come from the ``market_calendars`` table (holidays,
half-days, closures). When no calendar rows exist for an exchange, the service
falls back to Monday-Friday and reports ``uses_official_calendar=False`` so
callers can disclose the approximation instead of pretending holidays are known.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.market import Exchange, Instrument, MarketCalendar, PriceBar

MAX_SCAN_DAYS = 400


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class MarketSession:
    session_date: date
    timezone_name: str
    open_local: datetime | None
    close_local: datetime | None
    open_utc: datetime | None
    close_utc: datetime | None
    is_early_close: bool
    calendar_source: str
    is_explicit: bool


@dataclass
class TradingCalendar:
    exchange_code: str = "UNKNOWN"
    timezone_name: str = "UTC"
    explicit_sessions: dict[date, bool] = field(default_factory=dict)
    session_rows: dict[date, MarketCalendar] = field(default_factory=dict)

    def __post_init__(self) -> None:
        try:
            self.tz = ZoneInfo(self.timezone_name)
        except Exception:
            self.tz = ZoneInfo("UTC")

    @classmethod
    def for_exchange(cls, db: Session, exchange: Exchange) -> "TradingCalendar":
        rows = db.scalars(
            select(MarketCalendar).where(MarketCalendar.exchange_id == exchange.id)
        ).all()
        rows_by_date = {row.calendar_date: row for row in rows}
        return cls(
            exchange_code=exchange.code,
            timezone_name=exchange.timezone,
            explicit_sessions={day: row.is_trading_day for day, row in rows_by_date.items()},
            session_rows=rows_by_date,
        )

    @classmethod
    def for_instrument(cls, db: Session, instrument: Instrument) -> "TradingCalendar":
        exchange = db.get(Exchange, instrument.exchange_id) if instrument.exchange_id else None
        if exchange is None:
            return cls()
        return cls.for_exchange(db, exchange)

    @property
    def has_explicit_calendar(self) -> bool:
        return bool(self.explicit_sessions)

    @property
    def uses_official_calendar(self) -> bool:
        """Whether every loaded row claims an official source (not a completeness check)."""
        return bool(self.session_rows) and all(
            str(getattr(row, "calendar_source", "unknown")).lower().startswith("official")
            for row in self.session_rows.values()
        )

    def covers_range(self, start: date, end: date) -> bool:
        """True only when every calendar date in the requested range is explicit."""
        if end < start or not self.session_rows:
            return False
        current = start
        while current <= end:
            if current not in self.session_rows:
                return False
            current += timedelta(days=1)
        return True

    def has_verified_coverage(self, start: date, end: date) -> bool:
        return self.uses_official_calendar and self.covers_range(start, end)

    def is_session(self, day: date) -> bool:
        if day in self.explicit_sessions:
            return self.explicit_sessions[day]
        # Fallback: weekdays only. Exchange holidays are unknown here.
        return day.weekday() < 5

    def to_local(self, stamp: datetime) -> datetime:
        """Convert an aware timestamp to exchange-local time (naive input means UTC)."""
        return _aware(stamp).astimezone(self.tz)

    def to_utc(self, stamp: datetime) -> datetime:
        """Convert local exchange wall time to UTC; aware input is converted directly."""
        local = stamp.replace(tzinfo=self.tz) if stamp.tzinfo is None else stamp
        return local.astimezone(timezone.utc)

    @staticmethod
    def _parse_local_time(value: str | None) -> time | None:
        if not value:
            return None
        try:
            return time.fromisoformat(value)
        except ValueError:
            return None

    def session_for(self, day: date) -> MarketSession | None:
        """Return explicitly stored session bounds, including early closes.

        Weekday fallback can say whether a day is plausibly a session, but it
        never fabricates market hours or official holiday data.
        """
        if not self.is_session(day):
            return None
        row = self.session_rows.get(day)
        source = str(row.calendar_source or "unknown") if row else "weekday_fallback"
        open_time = self._parse_local_time(row.open_time) if row else None
        close_time = self._parse_local_time(row.close_time) if row else None
        open_local = datetime.combine(day, open_time, tzinfo=self.tz) if open_time else None
        close_local = datetime.combine(day, close_time, tzinfo=self.tz) if close_time else None
        return MarketSession(
            session_date=day,
            timezone_name=self.timezone_name,
            open_local=open_local,
            close_local=close_local,
            open_utc=open_local.astimezone(timezone.utc) if open_local else None,
            close_utc=close_local.astimezone(timezone.utc) if close_local else None,
            is_early_close=bool(row.is_early_close) if row else False,
            calendar_source=source,
            is_explicit=row is not None,
        )

    def next_session(self, day: date) -> date:
        current = day
        for _ in range(MAX_SCAN_DAYS):
            if self.is_session(current):
                return current
            current += timedelta(days=1)
        raise ValueError(f"No trading session found within {MAX_SCAN_DAYS} days of {day}")

    def add_sessions(self, day: date, count: int) -> date:
        """The date of the ``count``-th session strictly after ``day``."""
        if count < 0:
            raise ValueError("count must be >= 0")
        current = day
        for _ in range(count):
            current = self.next_session(current + timedelta(days=1))
        return current

    def sessions_between(self, start: date, end: date) -> list[date]:
        """Sessions strictly after ``start`` up to and including ``end``."""
        result: list[date] = []
        current = start + timedelta(days=1)
        while current <= end:
            if self.is_session(current):
                result.append(current)
            current += timedelta(days=1)
        return result

    def local_date(self, timestamp: datetime) -> date:
        return _aware(timestamp).astimezone(self.tz).date()

    def trading_date(self, bar: PriceBar) -> date:
        """Best trading date for a stored bar.

        Date-only daily bars (midnight UTC) represent the trading date itself,
        so converting them to a western timezone must not shift them back a day.
        """
        if bar.trading_date is not None:
            return bar.trading_date
        stamp = _aware(bar.timestamp)
        if stamp.hour == 0 and stamp.minute == 0 and stamp.second == 0 and stamp.microsecond == 0:
            return stamp.date()
        return stamp.astimezone(self.tz).date()
