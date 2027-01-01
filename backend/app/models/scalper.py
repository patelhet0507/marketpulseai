"""Scalper Mode: saved screens, operator-supplied fundamentals, and alert rules."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin


class ScalperSavedScreen(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A user's saved AND/OR screening strategy (no hardcoded SQL)."""

    __tablename__ = "scalper_saved_screens"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_scalper_screen_user_name"),
        Index("ix_scalper_screens_user", "user_id"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    query_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    universe: Mapped[str] = mapped_column(String(16), default="nse", nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), default="5m", nullable=False)
    is_preset: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class InstrumentFundamentals(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Provenance-tagged fundamentals from an operator-maintained dataset.

    Missing metrics stay NULL: the screener must report them as N/A and never
    treat them as passing a condition. Angel One does not supply these fields.
    """

    __tablename__ = "instrument_fundamentals"
    __table_args__ = (Index("ix_fundamentals_updated", "last_updated_at"),)

    instrument_id: Mapped[str] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(512))
    last_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    market_cap_cr: Mapped[float | None] = mapped_column(Float)
    profit_growth_5y: Mapped[float | None] = mapped_column(Float)
    sales_growth_5y: Mapped[float | None] = mapped_column(Float)
    avg_roe_5y: Mapped[float | None] = mapped_column(Float)
    avg_opm_5y: Mapped[float | None] = mapped_column(Float)
    debt_to_equity: Mapped[float | None] = mapped_column(Float)
    promoter_holding: Mapped[float | None] = mapped_column(Float)
    fii_holding: Mapped[float | None] = mapped_column(Float)
    dii_holding: Mapped[float | None] = mapped_column(Float)
    peg_ratio: Mapped[float | None] = mapped_column(Float)
    raw: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)


class ScalperAlert(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """User-owned intraday alert rule. Research-only; never places orders."""

    __tablename__ = "scalper_alerts"
    __table_args__ = (Index("ix_scalper_alerts_user_enabled", "user_id", "enabled"),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    instrument_id: Mapped[str | None] = mapped_column(ForeignKey("instruments.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="INFO", nullable=False)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_observed_value: Mapped[float | None] = mapped_column(Float)
    trigger_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ScalperAlertEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Deduplicated alert delivery log."""

    __tablename__ = "scalper_alert_events"
    __table_args__ = (
        UniqueConstraint("alert_id", "dedupe_key", name="uq_scalper_alert_dedupe"),
        Index("ix_scalper_alert_events_user_time", "user_id", "observed_at"),
    )

    alert_id: Mapped[str] = mapped_column(ForeignKey("scalper_alerts.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False)
    observed_value: Mapped[float | None] = mapped_column(Float)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    telegram_queued: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
