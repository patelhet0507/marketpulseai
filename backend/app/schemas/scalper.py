"""Request/response schemas for Scalper Mode."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORMBase
from app.services.scalper.query import QueryNode


class SavedScreenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = None
    query: QueryNode
    universe: Literal["nse", "bse", "both"] = "nse"
    timeframe: Literal["1m", "3m", "5m", "15m", "30m", "1h", "1d"] = "5m"


class SavedScreenUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    query: QueryNode | None = None
    universe: Literal["nse", "bse", "both"] | None = None
    timeframe: Literal["1m", "3m", "5m", "15m", "30m", "1h", "1d"] | None = None


class SavedScreenOut(ORMBase):
    id: str
    name: str
    description: str | None = None
    query: dict[str, Any]
    universe: str
    timeframe: str
    is_preset: bool
    created_at: datetime


class AlertCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    kind: Literal[
        "price_above", "price_below", "vwap_cross_up", "rsi_above", "rsi_below",
        "macd_bullish_cross", "macd_bearish_cross", "volume_spike",
        "breakout", "breakdown", "screen_match",
    ]
    instrument_id: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    severity: Literal["INFO", "WARNING", "CRITICAL"] = "INFO"
    cooldown_minutes: int = Field(default=15, ge=0, le=1440)
    enabled: bool = True


class AlertUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    params: dict[str, Any] | None = None
    severity: Literal["INFO", "WARNING", "CRITICAL"] | None = None
    cooldown_minutes: int | None = Field(default=None, ge=0, le=1440)
    enabled: bool | None = None


class AlertOut(ORMBase):
    id: str
    name: str
    kind: str
    instrument_id: str | None = None
    params: dict[str, Any]
    severity: str
    cooldown_minutes: int
    enabled: bool
    last_triggered_at: datetime | None = None
    last_observed_value: float | None = None
    trigger_count: int


class AlertEventOut(ORMBase):
    id: str
    alert_id: str
    observed_value: float | None = None
    observed_at: datetime
    message: str
    telegram_queued: bool


class FundamentalsImportRequest(BaseModel):
    csv: str = Field(min_length=10)
    source: str = Field(min_length=2, max_length=128)
    source_url: str | None = Field(default=None, max_length=512)
    last_updated_at: datetime


class ResolveSymbolRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=40)
    exchange: Literal["NSE", "BSE"] = "NSE"
