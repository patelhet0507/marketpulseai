"""Source registry, collection runs and ingestion jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin


class Source(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A configured upstream information provider.

    ``connector`` selects the adapter class; ``config`` holds adapter-specific
    settings (feed URL, query, API key reference name - never the secret itself).
    """

    __tablename__ = "sources"

    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    # news | exchange | regulator | macro | industry | social | price
    country: Mapped[str | None] = mapped_column(String(2))
    website_url: Mapped[str | None] = mapped_column(String(512))
    connector: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    auth_type: Mapped[str] = mapped_column(String(32), default="none")  # none, api_key, oauth, bearer
    secret_ref: Mapped[str | None] = mapped_column(String(64))  # env var *name*, never a value
    polling_interval_seconds: Mapped[int] = mapped_column(Integer, default=300)
    rate_limit: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    reliability_level: Mapped[str] = mapped_column(String(1), default="B")  # A/B/C/D
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    # Reliability bookkeeping (distinct from "last error text").
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_http_status: Mapped[int | None] = mapped_column(Integer)
    last_outcome: Mapped[str | None] = mapped_column(String(32))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    backoff_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    runs: Mapped[list["SourceRun"]] = relationship(back_populates="source")


class SourceRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "source_runs"
    __table_args__ = (Index("ix_source_runs_source_started", "source_id", "started_at"),)

    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24), default="running")  # running|success|partial|failed|skipped
    documents_found: Mapped[int] = mapped_column(Integer, default=0)
    documents_ingested: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    invalid: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    # Reliability metrics: a successful HTTP request is not automatically a
    # successful ingestion.
    http_status: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str | None] = mapped_column(String(32))  # SUCCESS|NO_NEW_DATA|EMPTY|FAILED|RATE_LIMITED|TIMEOUT|MALFORMED|NOT_CONFIGURED
    rate_limited: Mapped[bool] = mapped_column(Boolean, default=False)
    records_received: Mapped[int] = mapped_column(Integer, default=0)
    records_accepted: Mapped[int] = mapped_column(Integer, default=0)
    records_rejected: Mapped[int] = mapped_column(Integer, default=0)
    freshness_seconds: Mapped[float | None] = mapped_column(Float)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    stats: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)

    source: Mapped[Source] = relationship(back_populates="runs")


class IngestionJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "ingestion_jobs"
    __table_args__ = (Index("ix_ingestion_jobs_status", "status", "scheduled_at"),)

    source_id: Mapped[str | None] = mapped_column(ForeignKey("sources.id"))
    job_type: Mapped[str] = mapped_column(String(32), default="collect")  # collect|process|prices|evaluate
    status: Mapped[str] = mapped_column(String(24), default="pending")  # pending|running|success|failed
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stats: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
