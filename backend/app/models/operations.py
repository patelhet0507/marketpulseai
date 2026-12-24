"""Operational reliability records: job executions, alerts and scheduler leases."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin


class JobExecution(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Observability and retry state for scheduled/manual background jobs."""

    __tablename__ = "job_executions"
    __table_args__ = (
        Index("ix_job_executions_name_started", "job_name", "started_at"),
        Index("ix_job_executions_status_started", "status", "started_at"),
        UniqueConstraint("idempotency_key", name="uq_job_executions_idempotency"),
    )

    job_name: Mapped[str] = mapped_column(String(64), nullable=False)
    job_id: Mapped[str | None] = mapped_column(String(64))
    job_type: Mapped[str] = mapped_column(String(32), default="scheduled")  # scheduled|manual|retry|colab
    provider: Mapped[str | None] = mapped_column(String(64))
    resource_id: Mapped[str | None] = mapped_column(String(36))
    host_id: Mapped[str | None] = mapped_column(String(128))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default="running")  # running|success|failed|retry_scheduled|skipped|timeout
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=3)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    records_processed: Mapped[int] = mapped_column(Integer, default=0)
    records_rejected: Mapped[int] = mapped_column(Integer, default=0)
    stats: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


class OperationalAlert(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Deduplicated in-app alert; external delivery is disabled by default."""

    __tablename__ = "operational_alerts"
    __table_args__ = (
        Index("ix_operational_alerts_status", "status", "last_seen_at"),
        UniqueConstraint("dedup_key", name="uq_operational_alerts_dedup"),
    )

    dedup_key: Mapped[str] = mapped_column(String(128), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="warning")  # warning|critical
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|resolved
    source: Mapped[str] = mapped_column(String(32), nullable=False)  # ingestion|provider|scheduler|database|worker|migration|market_data
    resource_id: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_externally: Mapped[bool] = mapped_column(default=False)


class SchedulerLease(Base):
    """Single-row DB lease preventing duplicate scheduler processes."""

    __tablename__ = "scheduler_leases"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: "singleton")
    owner_host: Mapped[str] = mapped_column(String(128), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
