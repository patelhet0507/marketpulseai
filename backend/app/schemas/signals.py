"""Request schemas for the simple Market Signals section."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

ExchangeScope = Literal["NSE", "BSE", "ALL"]
SignalTimeframe = Literal["1m", "3m", "5m", "15m", "30m", "1h", "1d"]
SignalSort = Literal[
    "gainers", "losers", "volume", "momentum", "volatility", "signal", "updated", "ticker"
]


class SignalFeedRequest(BaseModel):
    exchange: ExchangeScope = "NSE"
    universe: str = Field(default="all", max_length=32)
    watchlist_id: str | None = None
    instrument_ids: list[str] = Field(default_factory=list, max_length=100)
    labels: list[str] = Field(default_factory=list, max_length=12)
    q: str | None = Field(default=None, max_length=64)
    price_min: float | None = Field(default=None, ge=0)
    price_max: float | None = Field(default=None, ge=0)
    min_market_cap_cr: float | None = Field(default=None, ge=0)
    sector: str | None = Field(default=None, max_length=64)
    timeframe: SignalTimeframe = "5m"
    sort: SignalSort = "signal"
    limit: int = Field(default=24, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
    scan_limit: int = Field(default=30, ge=1, le=60)


class ConstituentImportRequest(BaseModel):
    csv: str = Field(min_length=10)
    dataset_source: str = Field(min_length=2, max_length=128)
    dataset_date: date
    dataset_url: str | None = Field(default=None, max_length=512)
    replace_index: bool = Field(
        default=False,
        description="When true, replace all rows for each index_code present in the CSV.",
    )
