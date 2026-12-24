"""Market reference schemas."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field

from app.schemas.common import DataMode, ORMBase
from app.schemas.events import EventOut
from app.schemas.predictions import PredictionOut


class ExchangeOut(ORMBase):
    id: str
    code: str
    name: str
    country: str
    timezone: str
    currency: str
    is_active: bool
    capabilities: dict = Field(default_factory=dict)


class MarketCalendarOut(ORMBase):
    exchange_code: str
    calendar_date: date
    is_trading_day: bool
    open_time: str | None = None
    close_time: str | None = None
    is_early_close: bool = False
    holiday_name: str | None = None
    note: str | None = None
    calendar_source: str


class MarketSessionOut(BaseModel):
    exchange_code: str
    session_date: date
    timezone: str
    is_trading_day: bool
    open_local: datetime | None = None
    close_local: datetime | None = None
    open_utc: datetime | None = None
    close_utc: datetime | None = None
    is_early_close: bool = False
    calendar_source: str
    is_explicit: bool
    calendar_fully_verified: bool


class PriceProviderStatus(BaseModel):
    key: str
    display_name: str
    state: str
    realtime: bool
    delayed: bool
    historical: bool
    corporate_actions: bool
    restricted: bool
    access_type: str
    licensing_note: str
    rate_limit_per_minute: int | None = None
    rate_limit_note: str
    freshness_note: str
    supported_exchanges: list[str] = Field(default_factory=list)
    supported_asset_types: list[str] = Field(default_factory=list)
    last_status: str | None = None
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    notes: str


class ExchangeCoverage(BaseModel):
    exchange_id: str
    code: str
    name: str
    country: str
    timezone: str
    currency: str
    registry_status: str
    capability_notes: str
    prices_capability: str
    active_instruments: int = 0
    real_instruments_with_prices: int = 0
    missing_real_price_data: int = 0
    stale_real_instruments: int = 0
    demo_instruments_with_prices: int = 0
    latest_real_price_at: datetime | None = None
    latest_demo_price_at: datetime | None = None
    provider_mix: dict[str, int] = Field(default_factory=dict)


class MarketCoverage(BaseModel):
    generated_at: datetime
    stale_after_days: int
    exchanges: list[ExchangeCoverage] = Field(default_factory=list)
    price_providers: list[PriceProviderStatus] = Field(default_factory=list)
    note: str = "Counts describe records in this database only, not full exchange listings or live connectivity."


class InstrumentOut(ORMBase):
    id: str
    ticker: str
    name: str
    exchange_id: str
    isin: str | None = None
    sector: str | None = None
    industry: str | None = None
    country: str | None = None
    currency: str | None = None
    aliases: list[str] = Field(default_factory=list)
    is_active: bool = True
    status: str = "active"
    asset_type: str = "equity"
    provider_symbols: dict[str, str] = Field(default_factory=dict)
    parent_instrument_id: str | None = None
    meta: dict = Field(default_factory=dict)


class InstrumentDetail(InstrumentOut):
    exchange_code: str | None = None
    timezone: str | None = None  # inherited from the primary exchange; not duplicated on Instrument
    status: str = "active"
    asset_type: str = "equity"
    provider_symbols: dict[str, str] = Field(default_factory=dict)
    parent_instrument_id: str | None = None


class PriceBarOut(ORMBase):
    id: str
    instrument_id: str
    interval: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    adj_close: float | None = None
    volume: float | None = None
    currency: str | None = None
    source: str
    is_synthetic: bool


class PriceSeriesOut(ORMBase):
    instrument_id: str
    ticker: str
    interval: str
    bars: list[PriceBarOut]
    data_mode: str = "live"


class MarketIndexOut(ORMBase):
    code: str
    name: str
    country: str
    last: float | None = None
    change_pct: float | None = None
    as_of: datetime | None = None
    source: str = "unavailable"
    is_synthetic: bool = False


class CSVImportRequest(BaseModel):
    csv: str = Field(min_length=1, max_length=20_000_000)
    exchange_code: str | None = None
    update_existing: bool = False


class PriceCSVImportRequest(BaseModel):
    csv: str = Field(min_length=1, max_length=20_000_000)


class CalendarCSVImportRequest(BaseModel):
    csv: str = Field(min_length=1, max_length=20_000_000)
    update_existing: bool = False


class ImportReport(BaseModel):
    kind: str
    preview: bool = False
    rows: int
    imported: int
    updated: int = 0
    skipped: int
    conflicts: int = 0
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    imported_ids: list[str] = Field(default_factory=list)
    by_asset_type: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)


class PriceFetchResult(BaseModel):
    instrument_id: str
    ticker: str
    stored: int
    provider: str
    capabilities: dict = Field(default_factory=dict)
    data_mode: DataMode = "live"


class PriceDataIssueOut(ORMBase):
    id: str
    instrument_id: str
    source: str
    provider_timestamp: datetime | None = None
    issue_code: str
    severity: str
    reason: str
    row_data: dict = Field(default_factory=dict)
    resolved: bool
    resolved_at: datetime | None = None
    resolution_note: str | None = None
    created_at: datetime


class IssueResolveRequest(BaseModel):
    note: str = Field(min_length=3, max_length=2000)


class InstrumentQualityOut(BaseModel):
    instrument_id: str
    ticker: str
    exchange: str
    bars: int = 0
    first_bar_at: datetime | None = None
    last_bar_at: datetime | None = None
    freshness_seconds: float | None = None
    stale: bool = True
    synthetic_bars: int = 0
    suspect_bars: int = 0
    sources: dict[str, int] = Field(default_factory=dict)
    open_issues: int = 0
    missing_business_days: int = 0
    calendar_basis: str = "weekday_fallback"
    calendar_fully_verified: bool = False
    currencies: list[str] = Field(default_factory=list)
    adjustment_methods: list[str] = Field(default_factory=list)


class MarketDataQualitySummary(BaseModel):
    generated_at: datetime
    stale_after_days: int
    instruments_total: int
    instruments_with_data: int
    instruments_no_data: int
    instruments_stale: int
    total_bars: int
    suspect_bars: int
    synthetic_bars: int
    open_issues: int
    latest_bar_at: datetime | None = None
    provider_mix: dict[str, int] = Field(default_factory=dict)
    instruments: list[InstrumentQualityOut] = Field(default_factory=list)


class StockIntelligenceOut(ORMBase):
    instrument: InstrumentDetail
    latest_price: PriceBarOut | None = None
    price_change_5d: float | None = None
    volatility_20d_annualized: float | None = None
    events: list[EventOut] = Field(default_factory=list)
    predictions: list[PredictionOut] = Field(default_factory=list)
    watchlist_ids: list[str] = Field(default_factory=list)
    source_mix: dict[str, int] = Field(default_factory=dict)
    data_mode: DataMode = "live"
    notes: list[str] = Field(default_factory=list)
