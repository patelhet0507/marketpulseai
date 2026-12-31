"""Instruments, prices, stock intelligence and market indices."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select

from app.api.deps import DbSession, PaginationDep, SettingsDep
from app.connectors.prices import PRICE_PROVIDERS, get_price_provider
from app.core.errors import ConnectorUnavailable
from app.core.security import require_api_key
from app.models.events import EventEntity, NewsEvent
from app.models.market import Exchange, Instrument, MarketCalendar, PriceBar, PriceProviderRun
from app.models.sources import Source
from app.models.user import WatchlistItem
from app.schemas.common import DataMode
from app.schemas.events import EventOut
from app.schemas.market import (
    CSVImportRequest,
    CalendarCSVImportRequest,
    ExchangeOut,
    ImportReport,
    InstrumentDetail,
    ExchangeCoverage,
    MarketCoverage,
    MarketCalendarOut,
    MarketSessionOut,
    PriceProviderStatus,
    MarketIndexOut,
    PriceBarOut,
    PriceCSVImportRequest,
    PriceFetchResult,
    PriceSeriesOut,
    StockIntelligenceOut,
)
from app.schemas.predictions import PredictionOut
from app.services.imports import import_calendar_csv, import_instruments_csv, import_prices_csv
from app.services.market_data import PriceIngestionService
from app.services.market_snapshot import compute_market_indices
from app.services.trading_calendar import TradingCalendar
from app.services.serializers import fetch_prediction_outs, serialize_events

router = APIRouter(tags=["markets"], dependencies=[Depends(require_api_key)])


def _instrument_detail(instrument: Instrument, exchange_code: str | None, timezone_name: str | None = None) -> InstrumentDetail:
    detail = InstrumentDetail.model_validate(instrument)
    detail.exchange_code = exchange_code
    detail.timezone = timezone_name
    return detail


def _price_bars(db: DbSession, instrument_id: str, interval: str, limit: int) -> list[PriceBar]:
    return list(
        db.scalars(
            select(PriceBar)
            .where(PriceBar.instrument_id == instrument_id, PriceBar.interval == interval)
            .order_by(PriceBar.timestamp.desc())
            .limit(limit)
        ).all()
    )[::-1]


def _mode_from_flags(flags: list[bool]) -> DataMode:
    if not flags:
        return "live"
    synthetic = sum(1 for f in flags if f)
    if synthetic == 0:
        return "live"
    if synthetic == len(flags):
        return "demo"
    return "mixed"


@router.get("/exchanges", response_model=list[ExchangeOut])
def list_exchanges(db: DbSession):
    return db.scalars(select(Exchange).order_by(Exchange.country, Exchange.code)).all()


@router.get("/markets/coverage", response_model=MarketCoverage)
def market_coverage(db: DbSession, settings: SettingsDep):
    """Describe registry size and stored market data; never performs live probes."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=settings.price_stale_after_days)
    exchanges = db.scalars(select(Exchange).order_by(Exchange.country, Exchange.code)).all()
    active_counts = dict(db.execute(
        select(Instrument.exchange_id, func.count())
        .where(Instrument.is_active.is_(True))
        .group_by(Instrument.exchange_id)
    ).all())

    def latest_by_instrument(synthetic: bool) -> dict[str, tuple[str, datetime]]:
        rows = db.execute(
            select(Instrument.exchange_id, PriceBar.instrument_id, func.max(PriceBar.timestamp))
            .join(Instrument, Instrument.id == PriceBar.instrument_id)
            .where(
                Instrument.is_active.is_(True),
                PriceBar.interval == "1d",
                PriceBar.validation_status == "VALID",
                PriceBar.is_synthetic.is_(synthetic),
            )
            .group_by(Instrument.exchange_id, PriceBar.instrument_id)
        ).all()
        return {instrument_id: (exchange_id, stamp) for exchange_id, instrument_id, stamp in rows}

    real_latest = latest_by_instrument(False)
    demo_latest = latest_by_instrument(True)
    latest_real_by_exchange: dict[str, datetime] = {}
    latest_demo_by_exchange: dict[str, datetime] = {}
    real_counts: dict[str, int] = {}
    demo_counts: dict[str, int] = {}
    stale_counts: dict[str, int] = {}
    for exchange_id, stamp in real_latest.values():
        real_counts[exchange_id] = real_counts.get(exchange_id, 0) + 1
        normalized = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
        latest_real_by_exchange[exchange_id] = max(latest_real_by_exchange.get(exchange_id, normalized), normalized)
        if normalized < cutoff:
            stale_counts[exchange_id] = stale_counts.get(exchange_id, 0) + 1
    for exchange_id, stamp in demo_latest.values():
        demo_counts[exchange_id] = demo_counts.get(exchange_id, 0) + 1
        normalized = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
        latest_demo_by_exchange[exchange_id] = max(latest_demo_by_exchange.get(exchange_id, normalized), normalized)
    mix_rows = db.execute(
        select(Instrument.exchange_id, PriceBar.source, func.count())
        .join(Instrument, Instrument.id == PriceBar.instrument_id)
        .where(PriceBar.interval == "1d")
        .group_by(Instrument.exchange_id, PriceBar.source)
    ).all()
    mixes: dict[str, dict[str, int]] = {}
    for exchange_id, provider, count in mix_rows:
        mixes.setdefault(exchange_id, {})[provider] = int(count)

    exchange_rows = []
    for exchange in exchanges:
        count = int(active_counts.get(exchange.id, 0))
        real_count = int(real_counts.get(exchange.id, 0))
        caps = exchange.capabilities or {}
        exchange_rows.append(ExchangeCoverage(
            exchange_id=exchange.id,
            code=exchange.code,
            name=exchange.name,
            country=exchange.country,
            timezone=exchange.timezone,
            currency=exchange.currency,
            registry_status="ACTIVE_REGISTRY" if exchange.is_active else "INACTIVE_REGISTRY",
            capability_notes=str(caps.get("notes") or "No exchange capability notes configured."),
            prices_capability=str(caps.get("prices") or "not_configured"),
            active_instruments=count,
            real_instruments_with_prices=real_count,
            missing_real_price_data=max(0, count - real_count),
            stale_real_instruments=int(stale_counts.get(exchange.id, 0)),
            demo_instruments_with_prices=int(demo_counts.get(exchange.id, 0)),
            latest_real_price_at=latest_real_by_exchange.get(exchange.id),
            latest_demo_price_at=latest_demo_by_exchange.get(exchange.id),
            provider_mix=mixes.get(exchange.id, {}),
        ))

    provider_runs = db.scalars(
        select(PriceProviderRun).order_by(PriceProviderRun.started_at.desc()).limit(5000)
    ).all()
    last_run_by_provider: dict[str, PriceProviderRun] = {}
    last_success_by_provider: dict[str, datetime] = {}
    for run in provider_runs:
        last_run_by_provider.setdefault(run.provider_key, run)
        if run.status in {"success", "no_new_data"}:
            last_success_by_provider.setdefault(run.provider_key, run.finished_at)

    providers = []
    for key, provider_type in PRICE_PROVIDERS.items():
        provider = provider_type()
        caps = provider.capabilities
        last_run = last_run_by_provider.get(key)
        if last_run and last_run.status == "failed":
            state = "FAILED_LAST_ATTEMPT"
        elif key == "yahoo":
            state = "OPT_IN_ENABLED_NOT_PROBED" if settings.enable_yahoo_prices else "DISABLED"
        elif key == "angelone":
            configured = bool(settings.angelone_api_key and settings.angelone_client_code and settings.angelone_pin and settings.angelone_totp_secret)
            if not settings.angelone_enabled:
                state = "DISABLED"
            elif not configured:
                state = "NOT_CONFIGURED"
            elif last_run and last_run.status in {"success", "no_new_data"}:
                state = "HEALTHY_LAST_RUN"
            else:
                state = "CONFIGURED_NOT_PROBED"
        elif caps.restricted:
            state = "REQUIRES_AUTHORIZATION"
        else:
            state = "REGISTERED_NOT_PROBED"
        providers.append(PriceProviderStatus(
            key=key, display_name=provider.display_name, state=state,
            realtime=caps.realtime, delayed=caps.delayed, historical=caps.historical,
            corporate_actions=caps.corporate_actions, restricted=caps.restricted,
            access_type=caps.access_type, licensing_note=caps.licensing_note,
            rate_limit_per_minute=caps.rate_limit_per_minute,
            rate_limit_note=caps.rate_limit_note, freshness_note=caps.freshness_note,
            supported_exchanges=caps.supported_exchanges,
            supported_asset_types=caps.supported_asset_types,
            last_status=last_run.status if last_run else None,
            last_attempt_at=last_run.started_at if last_run else None,
            last_success_at=last_success_by_provider.get(key),
            last_error=last_run.error if last_run and last_run.status == "failed" else None,
            notes=caps.notes,
        ))
    return MarketCoverage(
        generated_at=now,
        stale_after_days=settings.price_stale_after_days,
        exchanges=exchange_rows,
        price_providers=providers,
        note="Exchange registry and stored daily bars only. No live connectivity is probed; counts are not full-market coverage.",
    )


@router.post("/markets/calendars/import/preview", response_model=ImportReport)
def preview_calendar(payload: CalendarCSVImportRequest, db: DbSession):
    report = import_calendar_csv(db, payload.csv, update_existing=payload.update_existing, commit=False)
    db.rollback()
    return report


@router.post("/markets/calendars/import", response_model=ImportReport)
def import_calendar(payload: CalendarCSVImportRequest, db: DbSession):
    return import_calendar_csv(db, payload.csv, update_existing=payload.update_existing)


@router.get("/markets/calendars/{exchange_code}/session", response_model=MarketSessionOut)
def get_market_session(
    exchange_code: str,
    db: DbSession,
    session_date: date = Query(alias="date"),
):
    exchange = db.scalar(select(Exchange).where(Exchange.code == exchange_code.upper()))
    if exchange is None:
        raise HTTPException(status_code=404, detail="Exchange not found")
    calendar = TradingCalendar.for_exchange(db, exchange)
    row = calendar.session_rows.get(session_date)
    session = calendar.session_for(session_date)
    return MarketSessionOut(
        exchange_code=exchange.code,
        session_date=session_date,
        timezone=exchange.timezone,
        is_trading_day=bool(session),
        open_local=session.open_local if session else None,
        close_local=session.close_local if session else None,
        open_utc=session.open_utc if session else None,
        close_utc=session.close_utc if session else None,
        is_early_close=session.is_early_close if session else False,
        calendar_source=row.calendar_source if row else "weekday_fallback",
        is_explicit=row is not None,
        calendar_fully_verified=calendar.has_verified_coverage(session_date, session_date),
    )


@router.get("/markets/calendars/{exchange_code}", response_model=list[MarketCalendarOut])
def list_market_calendar(
    exchange_code: str,
    db: DbSession,
    from_date: date | None = None,
    to_date: date | None = None,
):
    exchange = db.scalar(select(Exchange).where(Exchange.code == exchange_code.upper()))
    if exchange is None:
        raise HTTPException(status_code=404, detail="Exchange not found")
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="from_date must be on or before to_date")
    query = select(MarketCalendar).where(MarketCalendar.exchange_id == exchange.id)
    if from_date:
        query = query.where(MarketCalendar.calendar_date >= from_date)
    if to_date:
        query = query.where(MarketCalendar.calendar_date <= to_date)
    rows = db.scalars(query.order_by(MarketCalendar.calendar_date).limit(5000)).all()
    return [
        MarketCalendarOut(
            exchange_code=exchange.code,
            calendar_date=row.calendar_date,
            is_trading_day=row.is_trading_day,
            open_time=row.open_time,
            close_time=row.close_time,
            is_early_close=row.is_early_close,
            holiday_name=row.holiday_name,
            note=row.note,
            calendar_source=row.calendar_source,
        )
        for row in rows
    ]


@router.get("/instrument-filters")
def instrument_filter_options(db: DbSession):
    return {
        "countries": list(db.scalars(
            select(func.coalesce(Instrument.country, Exchange.country))
            .join(Exchange, Exchange.id == Instrument.exchange_id)
            .where(Instrument.is_active.is_(True))
            .distinct().order_by(func.coalesce(Instrument.country, Exchange.country))
        ).all()),
        "sectors": list(db.scalars(
            select(Instrument.sector).where(Instrument.is_active.is_(True), Instrument.sector.is_not(None))
            .distinct().order_by(Instrument.sector)
        ).all()),
        "exchanges": list(db.scalars(
            select(Exchange.code).where(Exchange.is_active.is_(True)).distinct().order_by(Exchange.code)
        ).all()),
    }


@router.get("/instruments", response_model=list[InstrumentDetail])
def list_instruments(
    db: DbSession,
    pagination: PaginationDep,
    q: str | None = None,
    exchange: str | None = None,
    sector: str | None = None,
    country: str | None = None,
    asset_type: str | None = None,
    status: str | None = None,
    active: bool = True,
):
    query = (
        select(Instrument, Exchange.code, Exchange.timezone)
        .join(Exchange, Exchange.id == Instrument.exchange_id)
        .where(Instrument.is_active.is_(active))
    )
    if q:
        pattern = f"%{q}%"
        query = query.where((Instrument.ticker.ilike(pattern)) | (Instrument.name.ilike(pattern)))
    if exchange:
        query = query.where(Exchange.code == exchange)
    if sector:
        query = query.where(Instrument.sector == sector)
    if country:
        query = query.where(Instrument.country == country)
    if asset_type:
        query = query.where(Instrument.asset_type == asset_type)
    if status:
        query = query.where(Instrument.status == status)
    rows = db.execute(
        query.order_by(Instrument.country, Exchange.code, Instrument.ticker)
        .offset(pagination.offset)
        .limit(pagination.limit)
    ).all()
    return [_instrument_detail(instrument, code, timezone_name) for instrument, code, timezone_name in rows]


@router.post("/instruments/import/preview", response_model=ImportReport)
def preview_instruments(payload: CSVImportRequest, db: DbSession):
    report = import_instruments_csv(
        db, payload.csv, default_exchange_code=payload.exchange_code,
        update_existing=payload.update_existing, commit=False,
    )
    db.rollback()
    return report


@router.post("/instruments/import", response_model=ImportReport)
def import_instruments(payload: CSVImportRequest, db: DbSession):
    """Import instruments from CSV text (the fully-free universe expansion path)."""
    return import_instruments_csv(
        db,
        payload.csv,
        default_exchange_code=payload.exchange_code,
        update_existing=payload.update_existing,
    )


@router.get("/instruments/{instrument_id}", response_model=InstrumentDetail)
def get_instrument(instrument_id: str, db: DbSession):
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    exchange = db.get(Exchange, instrument.exchange_id)
    return _instrument_detail(instrument, exchange.code if exchange else None, exchange.timezone if exchange else None)


@router.get("/instruments/{instrument_id}/prices", response_model=PriceSeriesOut)
def get_prices(
    instrument_id: str,
    db: DbSession,
    interval: str = "1d",
    limit: int = Query(default=365, ge=1, le=5000),
):
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    bars = _price_bars(db, instrument_id, interval, limit)
    return PriceSeriesOut(
        instrument_id=instrument.id,
        ticker=instrument.ticker,
        interval=interval,
        bars=[PriceBarOut.model_validate(b) for b in bars],
        data_mode=_mode_from_flags([b.is_synthetic for b in bars]),
    )


@router.post("/instruments/{instrument_id}/prices/import/preview", response_model=ImportReport)
def preview_prices(
    instrument_id: str,
    payload: PriceCSVImportRequest,
    db: DbSession,
    settings: SettingsDep,
):
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    report = import_prices_csv(
        db, instrument, payload.csv, jump_threshold=settings.price_jump_suspect_threshold,
        commit=False, notify_quality_alerts=False,
    )
    db.rollback()
    return report


@router.post("/instruments/{instrument_id}/prices/import", response_model=ImportReport)
def import_prices(
    instrument_id: str,
    payload: PriceCSVImportRequest,
    db: DbSession,
    settings: SettingsDep,
):
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    return import_prices_csv(
        db, instrument, payload.csv, jump_threshold=settings.price_jump_suspect_threshold
    )


def _preferred_price_provider(settings: SettingsDep, exchange_code: str | None, requested: str | None) -> str:
    if requested:
        return requested
    if (exchange_code or "").upper() in {"NSE", "BSE"}:
        if settings.angelone_enabled and settings.angelone_api_key and settings.angelone_client_code and settings.angelone_pin and settings.angelone_totp_secret:
            return "angelone"
        if settings.enable_yahoo_prices:
            return "yahoo"
        return "india_exchange_prices"
    return "yahoo"


@router.post("/instruments/{instrument_id}/prices/fetch", response_model=PriceFetchResult)
async def fetch_prices(
    instrument_id: str,
    db: DbSession,
    settings: SettingsDep,
    days: int = Query(default=365, ge=30, le=3650),
    provider: str | None = Query(default=None, description="Optional provider key; defaults to Angel One for NSE/BSE when configured"),
):
    """Fetch daily bars from the selected provider (Angel One primary for Indian market)."""
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    exchange = db.get(Exchange, instrument.exchange_id) if instrument.exchange_id else None
    ex_code = exchange.code if exchange else None
    provider_key = _preferred_price_provider(settings, ex_code, provider)
    price_provider = get_price_provider(provider_key)
    service = PriceIngestionService(db, settings, provider=price_provider)
    try:
        stored = await service.fetch_and_store(
            instrument,
            start=datetime.now(timezone.utc) - timedelta(days=days),
            end=datetime.now(timezone.utc),
        )
    except (ConnectorUnavailable, Exception) as exc:
        # Fallback for Indian market when Angel One fails and no explicit provider was requested.
        if provider is None and provider_key == "angelone" and (ex_code or "").upper() in {"NSE", "BSE"} and settings.enable_yahoo_prices:
            fallback = get_price_provider("yahoo")
            service = PriceIngestionService(db, settings, provider=fallback)
            stored = await service.fetch_and_store(
                instrument,
                start=datetime.now(timezone.utc) - timedelta(days=days),
                end=datetime.now(timezone.utc),
            )
            price_provider = fallback
        else:
            if isinstance(exc, ConnectorUnavailable):
                raise ConnectorUnavailable(str(exc)) from exc
            raise ConnectorError(f"Price provider error: {exc}") from exc
    bars = _price_bars(db, instrument.id, "1d", 1)
    return PriceFetchResult(
        instrument_id=instrument.id,
        ticker=instrument.ticker,
        stored=stored,
        provider=price_provider.key,
        capabilities=price_provider.capabilities.__dict__,
        data_mode=_mode_from_flags([bars[-1].is_synthetic]) if bars else "live",
    )


@router.get("/instruments/{instrument_id}/events", response_model=list[EventOut])
def instrument_events(
    instrument_id: str,
    db: DbSession,
    limit: int = Query(default=25, ge=1, le=200),
):
    if db.get(Instrument, instrument_id) is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    events = db.scalars(
        select(NewsEvent)
        .join(EventEntity, EventEntity.event_id == NewsEvent.id)
        .where(EventEntity.instrument_id == instrument_id)
        .order_by(NewsEvent.published_at.desc())
        .limit(limit)
    ).all()
    return serialize_events(db, list(events))


@router.get("/instruments/{instrument_id}/predictions", response_model=list[PredictionOut])
def instrument_predictions(
    instrument_id: str,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
):
    if db.get(Instrument, instrument_id) is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    return fetch_prediction_outs(db, instrument_id=instrument_id, limit=limit)


@router.get("/instruments/{instrument_id}/intelligence", response_model=StockIntelligenceOut)
def stock_intelligence(instrument_id: str, db: DbSession):
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    exchange = db.get(Exchange, instrument.exchange_id)
    bars = _price_bars(db, instrument_id, "1d", 120)
    latest = bars[-1] if bars else None

    change_5d = None
    volatility = None
    if len(bars) >= 6:
        change_5d = round(bars[-1].close / bars[-6].close - 1, 6)
    if len(bars) >= 21:
        closes = [b.close for b in bars]
        returns = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes)) if closes[i - 1]]
        if len(returns) >= 20:
            recent = returns[-20:]
            mean = sum(recent) / len(recent)
            variance = sum((r - mean) ** 2 for r in recent) / len(recent)
            volatility = round(math.sqrt(variance) * math.sqrt(252), 6)

    events = db.scalars(
        select(NewsEvent)
        .join(EventEntity, EventEntity.event_id == NewsEvent.id)
        .where(EventEntity.instrument_id == instrument_id)
        .order_by(NewsEvent.published_at.desc())
        .limit(25)
    ).all()
    event_outs = serialize_events(db, list(events))
    prediction_outs = fetch_prediction_outs(db, instrument_id=instrument_id, limit=50)
    watchlist_ids = list(
        db.scalars(select(WatchlistItem.watchlist_id).where(WatchlistItem.instrument_id == instrument_id)).all()
    )
    source_rows = db.execute(
        select(Source.name, func.count())
        .join(NewsEvent, NewsEvent.source_id == Source.id)
        .join(EventEntity, EventEntity.event_id == NewsEvent.id)
        .where(EventEntity.instrument_id == instrument_id)
        .group_by(Source.name)
        .order_by(func.count().desc())
        .limit(10)
    ).all()

    flags = [b.is_synthetic for b in bars] + [e.is_synthetic for e in event_outs]
    notes: list[str] = []
    if not bars:
        notes.append("No stored price history. Connect a permitted price provider or import data.")
    if not event_outs:
        notes.append("No matched news events yet. Run ingestion to collect from configured sources.")
    if not prediction_outs:
        notes.append("No AI predictions yet. Predictions appear after an event is matched to this instrument.")

    return StockIntelligenceOut(
        instrument=_instrument_detail(instrument, exchange.code if exchange else None, exchange.timezone if exchange else None),
        latest_price=PriceBarOut.model_validate(latest) if latest else None,
        price_change_5d=change_5d,
        volatility_20d_annualized=volatility,
        events=event_outs,
        predictions=prediction_outs,
        watchlist_ids=watchlist_ids,
        source_mix={name: count for name, count in source_rows},
        data_mode=_mode_from_flags(flags),
        notes=notes,
    )


@router.get("/markets/indices", response_model=list[MarketIndexOut])
def market_indices(db: DbSession):
    return compute_market_indices(db)
