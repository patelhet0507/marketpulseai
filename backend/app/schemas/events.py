"""News event and source schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import DataMode, ORMBase


class SourceOut(ORMBase):
    id: str
    key: str
    name: str
    category: str
    country: str | None = None
    website_url: str | None = None
    connector: str
    auth_type: str
    polling_interval_seconds: int
    rate_limit: dict = Field(default_factory=dict)
    reliability_level: str
    enabled: bool
    capabilities: dict = Field(default_factory=dict)
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error: str | None = None
    config: dict = Field(default_factory=dict)


class SourceUpdate(BaseModel):
    enabled: bool | None = None
    polling_interval_seconds: int | None = Field(default=None, ge=30, le=86400)
    config: dict | None = None
    reliability_level: Literal["A", "B", "C", "D"] | None = None


class SourceHealth(BaseModel):
    source_id: str
    key: str
    name: str
    category: str
    connector: str
    enabled: bool
    availability: Literal["AVAILABLE", "NOT_CONFIGURED", "RESTRICTED", "UNAVAILABLE", "DISABLED"] = "AVAILABLE"
    availability_reason: str = ""
    status: Literal[
        "healthy", "degraded", "failing", "rate_limited", "backoff",
        "stale", "unconfigured", "disabled",
    ]
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None
    last_error_at: datetime | None
    last_error: str | None
    last_http_status: int | None = None
    last_outcome: str | None = None
    consecutive_failures: int = 0
    backoff_until: datetime | None = None
    documents_ingested_24h: int = 0
    records_received_24h: int = 0
    records_accepted_24h: int = 0
    records_rejected_24h: int = 0
    duplicates_24h: int = 0
    errors_24h: int = 0
    rate_limited_24h: int = 0
    average_delay_seconds: float | None = None
    freshness_seconds: float | None = None
    capabilities: dict = Field(default_factory=dict)


class ConnectorHealthSummary(BaseModel):
    active_connectors: int
    failed_connectors: int
    disabled_connectors: int
    rate_limited_connectors: int = 0
    backoff_connectors: int = 0
    sources_available: int = 0
    sources_not_configured: int = 0
    sources_restricted: int = 0
    sources_unavailable: int = 0
    last_collection_at: datetime | None
    documents_24h: int
    records_received_24h: int = 0
    records_accepted_24h: int = 0
    records_rejected_24h: int = 0
    duplicates_24h: int = 0
    rate_limit_errors_24h: int
    auth_errors_24h: int
    data_delay_notes: list[str]
    sources: list[SourceHealth]
    data_mode: DataMode = "live"


class SourceRunOut(ORMBase):
    id: str
    source_id: str
    started_at: datetime
    finished_at: datetime | None
    status: str
    outcome: str | None = None
    http_status: int | None = None
    rate_limited: bool = False
    records_received: int = 0
    records_accepted: int = 0
    records_rejected: int = 0
    freshness_seconds: float | None = None
    duration_ms: int | None = None
    documents_found: int
    documents_ingested: int
    duplicates: int
    invalid: int
    errors: int
    error_message: str | None = None
    stats: dict = Field(default_factory=dict)


class EventEntityOut(ORMBase):
    id: str
    instrument_id: str
    role: str
    relevance: float
    sentiment: str
    confidence: float
    mapping_class: str = "UNVERIFIED"
    evidence: dict = Field(default_factory=dict)
    review_status: str = "AUTO"
    ticker: str | None = None
    company_name: str | None = None
    exchange: str | None = None


class EventOut(ORMBase):
    id: str
    headline: str
    summary: str | None = None
    url: str | None = None
    source_id: str
    source_name: str | None = None
    published_at: datetime
    first_seen_at: datetime
    event_category: str
    country: str | None = None
    industries: list[str] = Field(default_factory=list)
    sentiment: str
    novelty_score: float
    evidence_quality: float
    status: str
    verification_status: Literal["verified", "unverified", "demo"] = "unverified"
    is_synthetic: bool = False
    cluster_id: str | None = None
    cluster_relation: str | None = None
    entities: list[EventEntityOut] = Field(default_factory=list)
    prediction_count: int = 0
    evaluation_status: str | None = None
    meta: dict = Field(default_factory=dict)


class EventEntityMentionOut(ORMBase):
    id: str
    mention_text: str
    mention_type: str
    resolved_instrument_id: str | None = None
    confidence: float
    resolution_state: str = "unresolved"
    evidence: dict = Field(default_factory=dict)
    review_status: str = "AUTO"


class EventClusterOut(ORMBase):
    id: str
    canonical_event_id: str | None = None
    title: str
    event_category: str
    first_published_at: datetime
    last_published_at: datetime
    source_count: int = 1
    member_count: int = 1
    status: str = "active"


class EventClusterDetail(BaseModel):
    cluster: EventClusterOut | None = None
    relation: str | None = None
    members: list[EventOut] = Field(default_factory=list)


class EventDetail(EventOut):
    original_timezone: str | None = None
    published_at_original: str | None = None
    dedup_group: str = ""
    raw_document_status: str | None = None
    provenance: dict = Field(default_factory=dict)
    entity_mentions: list[EventEntityMentionOut] = Field(default_factory=list)
    cluster: EventClusterOut | None = None
    related_events: list[EventOut] = Field(default_factory=list)
    predictions: list[dict] = Field(default_factory=list)


class EventListResponse(BaseModel):
    items: list[EventOut]
    total: int
    limit: int
    offset: int
    data_mode: DataMode = "live"


class IngestRequest(BaseModel):
    source_keys: list[str] | None = None
    since_hours: int = Field(default=24, ge=1, le=24 * 14)
    max_documents_per_source: int = Field(default=50, ge=1, le=500)


class IngestResult(BaseModel):
    started_at: datetime
    finished_at: datetime
    runs: list[SourceRunOut]
    documents_ingested: int
    events_created: int
    errors: list[str] = Field(default_factory=list)
    data_mode: DataMode = "live"
