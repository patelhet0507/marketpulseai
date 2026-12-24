"""Market reference data: exchanges, instruments, listings, prices, calendars."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin


class Exchange(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "exchanges"

    code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)  # NSE, NYSE...
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    country: Mapped[str] = mapped_column(String(2), nullable=False)  # ISO 3166-1 alpha-2
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    mic: Mapped[str | None] = mapped_column(String(16))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)

    instruments: Mapped[list["Instrument"]] = relationship(back_populates="exchange")


class Instrument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "instruments"
    __table_args__ = (
        UniqueConstraint("exchange_id", "ticker", name="uq_instruments_exchange_ticker"),
        Index("ix_instruments_name", "name"),
    )

    ticker: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    exchange_id: Mapped[str] = mapped_column(ForeignKey("exchanges.id"), nullable=False, index=True)
    isin: Mapped[str | None] = mapped_column(String(16), unique=True)
    sector: Mapped[str | None] = mapped_column(String(128), index=True)
    industry: Mapped[str | None] = mapped_column(String(128))
    country: Mapped[str | None] = mapped_column(String(2))
    currency: Mapped[str | None] = mapped_column(String(3))
    aliases: Mapped[list[str]] = mapped_column(JSONType, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Lifecycle and taxonomy (kept in sync with is_active for older queries).
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active|inactive|delisted|unverified
    asset_type: Mapped[str] = mapped_column(String(24), default="equity", index=True)  # equity|index|etf|adr|...
    # Provider symbols are NOT canonical identity: yahoo/nse/bse may differ.
    provider_symbols: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    parent_instrument_id: Mapped[str | None] = mapped_column(ForeignKey("instruments.id"))
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)

    exchange: Mapped[Exchange] = relationship(back_populates="instruments")
    listings: Mapped[list["InstrumentListing"]] = relationship(back_populates="instrument")
    price_bars: Mapped[list["PriceBar"]] = relationship(back_populates="instrument")


class InstrumentListing(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "instrument_listings"
    __table_args__ = (UniqueConstraint("instrument_id", "exchange_id", "ticker", name="uq_listing"),)

    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False, index=True)
    exchange_id: Mapped[str] = mapped_column(ForeignKey("exchanges.id"), nullable=False, index=True)
    ticker: Mapped[str] = mapped_column(String(32), nullable=False)
    listing_type: Mapped[str] = mapped_column(String(32), default="primary")  # primary, cross, adr, gdr
    is_primary: Mapped[bool] = mapped_column(Boolean, default=True)
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)

    instrument: Mapped[Instrument] = relationship(back_populates="listings")


class PriceBar(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "price_bars"
    __table_args__ = (
        UniqueConstraint("instrument_id", "interval", "timestamp", name="uq_price_bar"),
        Index("ix_price_bars_instrument_time", "instrument_id", "timestamp"),
    )

    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    interval: Mapped[str] = mapped_column(String(16), default="1d")  # 1d, 1h, 5m...
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    adj_close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(3))
    source: Mapped[str] = mapped_column(String(64), default="unknown")
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    # Provenance and quality (never delete suspicious rows silently).
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trading_date: Mapped[date | None] = mapped_column(Date, index=True)
    adjustment_method: Mapped[str] = mapped_column(String(32), default="unknown")
    validation_status: Mapped[str] = mapped_column(String(16), default="VALID", index=True)  # VALID|SUSPECT
    quality_flags: Mapped[list[str]] = mapped_column(JSONType, default=list)
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)

    instrument: Mapped[Instrument] = relationship(back_populates="price_bars")


class PriceProviderRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Auditable outcome of a price-provider request; never implies real-time data."""

    __tablename__ = "price_provider_runs"
    __table_args__ = (
        Index("ix_price_provider_runs_provider_started", "provider_key", "started_at"),
        Index("ix_price_provider_runs_instrument_started", "instrument_id", "started_at"),
    )

    provider_key: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_id: Mapped[str | None] = mapped_column(ForeignKey("instruments.id"))
    symbol: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(24), nullable=False)  # success|no_new_data|failed
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_received: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_stored: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


class PriceDataIssue(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Auditable record of a rejected/suspicious price row.

    Bad rows are never inserted into price_bars and never dropped silently:
    the reason and the original values are preserved here.
    """

    __tablename__ = "price_data_issues"
    __table_args__ = (Index("ix_price_issues_instrument_created", "instrument_id", "created_at"),)

    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="unknown")
    provider_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issue_code: Mapped[str] = mapped_column(String(48), index=True)
    severity: Mapped[str] = mapped_column(String(16), default="REJECT")  # REJECT|SUSPECT|INFO
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    row_data: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_note: Mapped[str | None] = mapped_column(Text)


class MarketCalendar(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "market_calendars"
    __table_args__ = (UniqueConstraint("exchange_id", "calendar_date", name="uq_calendar_day"),)

    exchange_id: Mapped[str] = mapped_column(ForeignKey("exchanges.id"), nullable=False, index=True)
    calendar_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_trading_day: Mapped[bool] = mapped_column(Boolean, default=True)
    open_time: Mapped[str | None] = mapped_column(String(8))  # local HH:MM
    close_time: Mapped[str | None] = mapped_column(String(8))
    holiday_name: Mapped[str | None] = mapped_column(String(128))
    note: Mapped[str | None] = mapped_column(Text)
    is_early_close: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    calendar_source: Mapped[str] = mapped_column(String(64), default="operator_import", nullable=False)
