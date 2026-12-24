"""Operational health, job execution and alert response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORMBase

HealthState = Literal["HEALTHY", "DEGRADED", "UNHEALTHY"]


class ComponentHealth(BaseModel):
    name: str
    state: HealthState
    detail: str
    checked_at: datetime
    metrics: dict[str, Any] = Field(default_factory=dict)


class JobExecutionOut(ORMBase):
    job_name: str
    job_id: str | None = None
    job_type: str
    provider: str | None = None
    resource_id: str | None = None
    host_id: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    duration_ms: int | None = None
    status: str
    retry_count: int
    max_retries: int
    next_retry_at: datetime | None = None
    error: str | None = None
    records_processed: int
    records_rejected: int


class AlertOut(ORMBase):
    dedup_key: str
    code: str
    severity: str
    status: str
    source: str
    resource_id: str | None = None
    title: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    occurrence_count: int
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None = None
    delivered_externally: bool = False


class OperationsHealthOut(BaseModel):
    state: HealthState
    timestamp: datetime
    components: dict[str, ComponentHealth]
    active_alerts: list[AlertOut] = Field(default_factory=list)
    recent_jobs: list[JobExecutionOut] = Field(default_factory=list)
    failed_jobs: list[JobExecutionOut] = Field(default_factory=list)
    data_freshness: dict[str, Any] = Field(default_factory=dict)
    last_successful_ingestion: datetime | None = None
    provider_summary: dict[str, Any] = Field(default_factory=dict)
    worker_availability: dict[str, Any] = Field(default_factory=dict)
    scheduler_status: dict[str, Any] = Field(default_factory=dict)
    note: str = (
        "State is derived from database, migration, scheduler, provider, worker and "
        "market-data checks. Colab runtimes are pull-based and never assumed continuously available."
    )
