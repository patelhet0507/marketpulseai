"""Dashboard overview aggregate schema."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.common import DataMode
from app.schemas.events import EventOut
from app.schemas.market import MarketIndexOut
from app.schemas.ml import ColabStatus
from app.schemas.predictions import LeaderboardRow, PredictionOut


class StockAffectedOut(BaseModel):
    instrument_id: str
    ticker: str
    company_name: str
    exchange: str
    prediction_count: int
    latest_direction: str
    max_impact: str


class SourceUpdateOut(BaseModel):
    source_id: str
    name: str
    category: str
    last_success_at: datetime | None
    last_error: str | None = None


class ActiveModelOut(BaseModel):
    model_id: str
    name: str
    version: str
    kind: str
    adapter_key: str | None
    available: bool
    availability_reason: str | None = None


class StatusCountOut(BaseModel):
    label: str
    count: int


class DataQualityOut(BaseModel):
    real_events: int = 0
    demo_events: int = 0
    verified_mappings: int = 0
    unverified_mappings: int = 0
    instruments_total: int = 0
    instruments_with_prices: int = 0
    instrument_coverage_pct: float | None = None
    fresh_instruments: int = 0
    stale_instruments: int = 0
    no_price_instruments: int = 0
    latest_price_at: datetime | None = None
    provider_health: dict[str, int] = Field(default_factory=dict)
    failed_ingestions_24h: int = 0
    latest_successful_ingestion: datetime | None = None
    delayed_sources: int = 0
    unavailable_sources: int = 0
    restricted_sources: int = 0
    not_configured_sources: int = 0
    statuses: list[StatusCountOut] = Field(default_factory=list)


class OverviewOut(BaseModel):
    generated_at: datetime
    data_mode: DataMode
    indices: list[MarketIndexOut]
    important_events: list[EventOut]
    direction_counts: dict[str, int]
    high_impact_predictions: list[PredictionOut]
    top_affected_stocks: list[StockAffectedOut]
    latest_source_updates: list[SourceUpdateOut]
    model_performance: list[LeaderboardRow]
    active_models: list[ActiveModelOut]
    colab: ColabStatus
    data_quality: DataQualityOut = Field(default_factory=DataQualityOut)
    counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
