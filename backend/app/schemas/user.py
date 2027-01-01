"""Watchlist, notification and settings schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORMBase


class WatchlistCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = None
    is_default: bool = False
    is_scalper: bool = False


class WatchlistUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    is_default: bool | None = None
    is_scalper: bool | None = None


class WatchlistItemCreate(BaseModel):
    instrument_id: str
    note: str | None = None
    pinned: bool = False


class WatchlistItemUpdate(BaseModel):
    note: str | None = None
    pinned: bool | None = None


class PushTokenRegister(BaseModel):
    token: str = Field(min_length=10, max_length=4096)
    platform: str = Field(default="web", max_length=32)
    device_label: str | None = Field(default=None, max_length=128)


class WatchlistItemOut(ORMBase):
    id: str
    watchlist_id: str
    instrument_id: str
    note: str | None = None
    pinned: bool = False
    ticker: str | None = None
    company_name: str | None = None
    exchange: str | None = None
    country: str | None = None
    sector: str | None = None
    latest_price: float | None = None
    price_currency: str | None = None
    price_at: datetime | None = None
    price_age_hours: float | None = None
    price_is_stale: bool | None = None
    price_source: str | None = None
    price_is_synthetic: bool = False
    recent_events: list[dict[str, Any]] = Field(default_factory=list)
    recent_predictions: list[dict[str, Any]] = Field(default_factory=list)


class WatchlistOut(ORMBase):
    id: str
    name: str
    description: str | None = None
    is_default: bool
    is_scalper: bool = False
    items: list[WatchlistItemOut] = Field(default_factory=list)
    created_at: datetime


class SavedResearchCreate(BaseModel):
    resource_type: str = Field(min_length=2, max_length=32)
    resource_id: str = Field(min_length=1, max_length=36)
    title: str = Field(min_length=1, max_length=255)
    note: str | None = None


class SavedResearchOut(ORMBase):
    id: str
    resource_type: str
    resource_id: str
    title: str
    note: str | None = None
    created_at: datetime


class ReviewActionCreate(BaseModel):
    item_type: Literal["mapping", "event_classification", "source_quality", "entity_mention"]
    item_id: str = Field(min_length=1, max_length=36)
    decision: Literal["CONFIRM", "CORRECT", "REJECT"]
    corrected_value: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(min_length=5, max_length=2000)
    reviewer: str = Field(min_length=1, max_length=128)


class ReviewActionOut(ORMBase):
    id: str
    item_type: str
    item_id: str
    decision: str
    original_value: dict[str, Any] = Field(default_factory=dict)
    corrected_value: dict[str, Any] = Field(default_factory=dict)
    reason: str
    reviewer: str
    created_at: datetime


class ReviewQueueItemOut(BaseModel):
    item_type: str
    item_id: str
    title: str
    subtitle: str | None = None
    reason: str
    confidence: float | None = None
    mapping_class: str | None = None
    event_id: str | None = None
    instrument_id: str | None = None
    current_value: dict[str, Any] = Field(default_factory=dict)
    latest_action: ReviewActionOut | None = None


class NotificationOut(ORMBase):
    id: str
    event_id: str | None = None
    prediction_id: str | None = None
    title: str
    body: str
    priority: str
    channel: str
    status: str
    sent_at: datetime | None = None
    read_at: datetime | None = None
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class NotificationThresholds(BaseModel):
    min_priority: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "HIGH"
    min_confidence: float = Field(default=0.55, ge=0, le=1)
    min_impact: Literal["low", "medium", "high", "critical"] = "medium"
    notify_on_model_disagreement: bool = True
    notify_on_watchlist_events: bool = True
    notify_on_high_relevance: bool = True
    notify_on_verified_high_impact: bool = True
    notify_on_new_predictions: bool = True
    notify_on_prediction_outcomes: bool = True
    notify_on_provider_warnings: bool = False
    notify_on_data_quality_warnings: bool = False
    notify_demo_events: bool = False
    quiet_hours_start: str | None = "22:00"  # local HH:MM
    quiet_hours_end: str | None = "07:00"
    timezone: str = "Asia/Kolkata"
    push_enabled: bool = False


class PushDeviceOut(BaseModel):
    id: str
    platform: str
    device_label: str | None = None
    registered_at: datetime | None = None


class SettingOut(ORMBase):
    key: str
    value: dict[str, Any]


class SettingUpdate(BaseModel):
    value: dict[str, Any]


class AuditLogOut(ORMBase):
    id: str
    actor: str
    user_id: str | None = None
    action: str
    entity_type: str | None = None
    entity_id: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    ip_address: str | None = None
    outcome: str = "SUCCESS"
    correlation_id: str | None = None
    created_at: datetime
