"""Scalper Mode API: intraday screening, market data, watchlists and alerts.

All routes require the existing authentication principal and enforce per-user
ownership for saved screens, watchlist actions and alerts. Research only: no
order placement or trading functionality exists here.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.core.rbac import Permission, require_permission
from app.core.security import AuthContext, require_api_key
from app.db.base import new_uuid, utcnow
from app.models.market import Exchange, Instrument, PriceBar
from app.models.scalper import InstrumentFundamentals, ScalperAlert, ScalperAlertEvent, ScalperSavedScreen
from app.models.user import Watchlist, WatchlistItem
from app.schemas.scalper import (
    AlertCreate, AlertEventOut, AlertOut, AlertUpdate,
    FundamentalsImportRequest, ResolveSymbolRequest,
    SavedScreenCreate, SavedScreenOut, SavedScreenUpdate,
)
from app.services.angelone import get_angelone_master, resolve_or_refresh_master
from app.services.scalper.alerts import process_alerts
from app.services.scalper.fundamentals import import_fundamentals_csv
from app.services.scalper.market import ScalperMarketService
from app.services.scalper.query import (
    ALL_FIELDS, FUNDAMENTAL_FIELDS, FUNDAMENTAL_PRESETS, PRESET_STRATEGIES,
    ScreenRequest, TECHNICAL_FIELDS, FLAG_FIELDS, count_conditions, evaluate_node,
)
from app.services.scalper.scoring import DEFAULT_WEIGHTS, compute_score
from app.services.scalper.market import INTERVAL_MINUTES
from app.api.routes.user import _owner, _owned_watchlist

router = APIRouter(prefix="/scalper", tags=["scalper"], dependencies=[Depends(require_api_key)])

DISCLAIMER = (
    "Research-only workspace. MarketPulseAI does not place orders, execute trades, "
    "transfer funds or guarantee returns. Angel One SmartAPI supplies market data only; "
    "fundamentals require a separately maintained, attributed dataset."
)


def _service(db: DbSession, settings: SettingsDep) -> ScalperMarketService:
    return ScalperMarketService(db, settings)


def _screen_out(row: ScalperSavedScreen) -> SavedScreenOut:
    return SavedScreenOut(
        id=row.id, name=row.name, description=row.description,
        query=row.query_json or {}, universe=row.universe or "nse",
        timeframe=row.timeframe or "5m", is_preset=row.is_preset,
        created_at=row.created_at,
    )


def _alert_out(row: ScalperAlert) -> AlertOut:
    return AlertOut.model_validate(row)


def _flatten(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in results:
        if "results" in item:
            out.extend(_flatten(item["results"]))
        else:
            out.append(item)
    return out


def _owned_screen(db: DbSession, screen_id: str, owner: str) -> ScalperSavedScreen:
    row = db.scalar(select(ScalperSavedScreen).where(
        ScalperSavedScreen.id == screen_id, ScalperSavedScreen.user_id == owner
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Saved screen not found")
    return row


def _owned_alert(db: DbSession, alert_id: str, owner: str) -> ScalperAlert:
    row = db.scalar(select(ScalperAlert).where(
        ScalperAlert.id == alert_id, ScalperAlert.user_id == owner
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return row


def _indian_universe(
    db: DbSession,
    *,
    exchange_filter: str = "nse",
    search: str | None = None,
    watchlist_id: str | None = None,
    owner: str | None = None,
    max_instruments: int = 40,
) -> list[tuple[Instrument, Exchange]]:
    query = (
        select(Instrument, Exchange)
        .join(Exchange, Exchange.id == Instrument.exchange_id)
        .where(
            Instrument.is_active.is_(True),
            Exchange.code.in_(["NSE", "BSE"]),
            Instrument.ticker.not_like("^%"),
        )
    )
    if exchange_filter in {"nse", "bse"}:
        query = query.where(Exchange.code == exchange_filter.upper())
    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(Instrument.ticker.ilike(pattern) | Instrument.name.ilike(pattern))
    if watchlist_id:
        if owner is None:
            raise HTTPException(status_code=400, detail="Watchlist filter requires a user context")
        _owned_watchlist(db, watchlist_id, owner)
        query = query.join(WatchlistItem, WatchlistItem.instrument_id == Instrument.id).where(
            WatchlistItem.watchlist_id == watchlist_id
        )
    rows = db.execute(query.order_by(Instrument.ticker, Exchange.code).limit(max_instruments)).all()
    return [(inst, ex) for inst, ex in rows]


@router.get("/config")
def scalper_config(settings: SettingsDep):
    """Static capabilities, field catalog, presets and non-sensitive status."""
    return {
        "disclaimer": DISCLAIMER,
        "fields": ALL_FIELDS,
        "fundamental_fields": FUNDAMENTAL_FIELDS,
        "technical_fields": TECHNICAL_FIELDS,
        "flag_fields": FLAG_FIELDS,
        "fundamental_presets": FUNDAMENTAL_PRESETS,
        "preset_strategies": PRESET_STRATEGIES,
        "operators": ["gt", "gte", "lt", "lte", "eq", "between", "pct_change"],
        "timeframes": sorted(INTERVAL_MINUTES),
        "score_weights": DEFAULT_WEIGHTS,
        "angelone": {
            "enabled": settings.angelone_enabled,
            "configured": settings.angelone_configured,
            "historical_enabled": settings.angelone_historical_enabled,
            "stream_enabled": settings.angelone_stream_enabled,
            "market_data_only": True,
        },
        "data_statuses": {
            "live": "Fresh Angel One quote/candle received within 30 seconds",
            "delayed": "Angel One quote received within 5 minutes",
            "cached": "Cached or stored real bars; no fresh quote",
            "stale": "Data too old to generate live signals",
            "unavailable": "No real market data returned; no values fabricated",
        },
        "fundamentals_note": (
            "Angel One does not supply fundamentals. Metrics are N/A until an operator "
            "imports an attributed dataset; missing values never pass a filter."
        ),
    }


@router.get("/overview")
async def scalper_overview(db: DbSession, settings: SettingsDep):
    """Market status, indices, breadth and leaders from real available data only."""
    service = _service(db, settings)
    status = service.market_status()
    indices = db.scalars(
        select(Instrument).where(Instrument.ticker.in_(["^NSEI", "^NSEBANK", "NIFTY BANK", "^BSESN"]))
    ).all()
    index_rows: list[dict[str, Any]] = []
    for inst in indices:
        bars = list(db.scalars(
            select(PriceBar).where(PriceBar.instrument_id == inst.id, PriceBar.interval == "1d")
            .order_by(PriceBar.timestamp.desc()).limit(2)
        ).all())[::-1]
        last = bars[-1] if bars else None
        change = ((last.close / bars[0].close) - 1.0) * 100.0 if (len(bars) == 2 and bars[0].close) else None
        index_rows.append({
            "ticker": inst.ticker, "name": inst.name,
            "last": last.close if last else None,
            "change_pct": round(change, 3) if change is not None else None,
            "as_of": last.timestamp.isoformat() if last else None,
            "source": last.source if last else "unavailable",
            "data_status": "cached" if last else "unavailable",
        })
    universe = _indian_universe(db, max_instruments=25)
    quotes, error = await service.fetch_quotes([inst for inst, _ in universe])
    snapshots = []
    for inst, ex in universe:
        snap = await service.build_snapshot(inst, "5m", quote=quotes.get(inst.id), quote_error=error)
        if snap["values"].get("ltp") is not None and not snap["stale"]:
            snapshots.append(snap)
    changes = [s["values"].get("pct_change") for s in snapshots if s["values"].get("pct_change") is not None]
    with_volume = [s for s in snapshots if s["values"].get("volume") is not None]
    volatility = [s["values"].get("atr_pct") for s in snapshots if s["values"].get("atr_pct") is not None]
    gainers = sorted(
        [s for s in snapshots if s["values"].get("pct_change") is not None],
        key=lambda s: s["values"]["pct_change"], reverse=True,
    )[:5]
    losers = sorted(
        [s for s in snapshots if s["values"].get("pct_change") is not None],
        key=lambda s: s["values"]["pct_change"],
    )[:5]
    leaders = sorted(with_volume, key=lambda s: s["values"]["volume"], reverse=True)[:5]
    return {
        "market_status": status,
        "indices": index_rows,
        "breadth": {
            "evaluated": len(snapshots),
            "advancing": sum(1 for c in changes if c > 0),
            "declining": sum(1 for c in changes if c < 0),
            "unchanged": sum(1 for c in changes if c == 0),
            "unavailable": len(universe) - len(changes),
            "data_status": "live" if quotes and not error else ("unavailable" if error else "cached"),
            "note": "Breadth covers only the locally registered NSE/BSE universe, not the full market.",
        },
        "top_gainers": [
            {"ticker": s["ticker"], "exchange": s["exchange"],
             "ltp": s["values"].get("ltp"), "pct_change": s["values"].get("pct_change"),
             "data_status": s["data_status"]} for s in gainers
        ],
        "top_losers": [
            {"ticker": s["ticker"], "exchange": s["exchange"],
             "ltp": s["values"].get("ltp"), "pct_change": s["values"].get("pct_change"),
             "data_status": s["data_status"]} for s in losers
        ],
        "volume_leaders": [
            {"ticker": s["ticker"], "exchange": s["exchange"],
             "volume": s["values"].get("volume"), "relative_volume": s["values"].get("relative_volume"),
             "data_status": s["data_status"]} for s in leaders
        ],
        "volatility_overview": {
            "median_atr_pct": sorted(volatility)[len(volatility) // 2] if volatility else None,
            "samples": len(volatility),
            "note": "ATR as % of LTP across available universe; N/A when candles are unavailable.",
        },
        "error": error,
        "disclaimer": DISCLAIMER,
    }


@router.get("/instruments")
def list_scalper_instruments(
    db: DbSession,
    q: str | None = None,
    exchange: str | None = Query(default=None, pattern="^(NSE|BSE)$"),
    limit: int = Query(default=50, ge=1, le=200),
):
    query = (
        select(Instrument, Exchange.code)
        .join(Exchange, Exchange.id == Instrument.exchange_id)
        .where(Instrument.is_active.is_(True), Exchange.code.in_(["NSE", "BSE"]))
        .where(Instrument.ticker.not_like("^%"))
    )
    if q:
        pattern = f"%{q.strip()}%"
        query = query.where(Instrument.ticker.ilike(pattern) | Instrument.name.ilike(pattern))
    if exchange:
        query = query.where(Exchange.code == exchange.upper())
    rows = db.execute(query.order_by(Instrument.ticker).limit(limit)).all()
    return [
        {"id": inst.id, "ticker": inst.ticker, "name": inst.name,
         "exchange": code, "sector": inst.sector, "provider_symbols": inst.provider_symbols}
        for inst, code in rows
    ]


@router.get("/master/search")
async def search_angelone_master(
    q: str = Query(min_length=2, max_length=64),
    exchange: str | None = Query(default=None, pattern="^(NSE|BSE)$"),
    limit: int = Query(default=25, ge=1, le=50),
):
    """Search the public Angel One scrip master (cached; no credentials needed)."""
    master = get_angelone_master()
    if master.count() == 0:
        try:
            await master.refresh(force=False)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Angel One instrument master unavailable") from exc
    return master.search(query=q, exchange=exchange, limit=limit)


@router.post("/instruments/resolve")
async def resolve_instrument(payload: ResolveSymbolRequest, db: DbSession):
    """Register an NSE/BSE equity from the live public scrip master (additive)."""
    ticker = payload.ticker.strip().upper().split("-EQ")[0]
    token = await resolve_or_refresh_master(exchange=payload.exchange, ticker=ticker)
    if token is None:
        raise HTTPException(status_code=404, detail="Symbol not found in Angel One instrument master")
    exchange = db.scalar(select(Exchange).where(Exchange.code == payload.exchange))
    if exchange is None:
        raise HTTPException(status_code=503, detail="Exchange registry missing; run seed first")
    existing = db.scalar(
        select(Instrument).where(
            Instrument.exchange_id == exchange.id,
            Instrument.ticker == ticker,
        )
    )
    if existing is None:
        existing = Instrument(
            id=new_uuid(),
            exchange_id=exchange.id,
            ticker=ticker,
            name=token.name or ticker,
            country="IN",
            currency="INR",
            is_active=True,
            provider_symbols={"angelone": {"token": token.token, "symbol": token.symbol, "exchange": token.exchange}},
        )
        db.add(existing)
        db.commit()
        db.refresh(existing)
    else:
        symbols = dict(existing.provider_symbols or {})
        symbols["angelone"] = {"token": token.token, "symbol": token.symbol, "exchange": token.exchange}
        existing.provider_symbols = symbols
        db.commit()
    return {
        "id": existing.id, "ticker": existing.ticker, "name": existing.name,
        "exchange": exchange.code, "token": token.token, "angelone_symbol": token.symbol,
    }


@router.post("/screen")
async def run_screen(payload: ScreenRequest, db: DbSession, settings: SettingsDep, ctx: AuthContext = Depends(require_api_key)):
    """Evaluate a validated AND/OR query against real NSE/BSE market data."""
    count_conditions(payload.query)
    owner = _owner(ctx)
    universe = _indian_universe(
        db,
        exchange_filter=payload.universe,
        search=payload.search,
        watchlist_id=payload.watchlist_id,
        owner=owner,
        max_instruments=payload.max_instruments,
    )
    service = _service(db, settings)
    quotes, quote_error = await service.fetch_quotes([inst for inst, _ in universe])
    evaluated: list[dict[str, Any]] = []
    for inst, ex in universe:
        snap = await service.build_snapshot(inst, payload.timeframe, quote=quotes.get(inst.id), quote_error=quote_error)
        fund = service.fundamentals_for(inst.id)
        values = {**snap["values"], **{k: v for k, v in fund.items() if k in FUNDAMENTAL_FIELDS}}
        result = evaluate_node(payload.query, values, series=snap.get("series"), stale=snap["stale"])
        details = _flatten(result["results"])
        score_info = compute_score(snap["values"], fund, stale=snap["stale"])
        evaluated.append({
            "instrument_id": inst.id,
            "ticker": inst.ticker,
            "name": inst.name,
            "exchange": ex.code,
            "matched": bool(result["passed"]),
            "data_status": snap["data_status"],
            "stale": snap["stale"],
            "observed_at": snap["observed_at"],
            "provider": snap["provider"],
            "error": snap["error"],
            "values": values,
            "fundamentals": fund,
            "conditions": details,
            "score": score_info,
            "quote": snap["quote"],
            "last_closed_candle_at": snap["last_closed_candle_at"],
        })

    sort_key = payload.sort_by or "score"
    def sort_value(row: dict[str, Any]) -> float | str | None:
        if sort_key == "score":
            return row["score"]["score"]
        if sort_key == "ticker":
            return row["ticker"]
        if sort_key == "data_status":
            return row["data_status"]
        return row["values"].get(sort_key)

    evaluated.sort(
        key=lambda r: (sort_value(r) is None, sort_value(r) if sort_value(r) is not None else 0),
        reverse=payload.sort_dir == "desc",
    )
    matched_rows = [r for r in evaluated if r["matched"]]
    return {
        "total_universe": len(universe),
        "evaluated": len(evaluated),
        "matched_count": len(matched_rows),
        "query": payload.query.model_dump(),
        "timeframe": payload.timeframe,
        "market_status": service.market_status(),
        "items": matched_rows[payload.offset : payload.offset + payload.limit],
        "all_items": evaluated,
        "error": quote_error,
        "disclaimer": DISCLAIMER,
    }


@router.get("/stock/{instrument_id}")
async def scalper_stock_detail(
    instrument_id: str, db: DbSession, settings: SettingsDep,
    timeframe: str = Query(default="5m", pattern="^(1m|3m|5m|15m|30m|1h|1d)$"),
):
    """Candles, overlays, technical explanations, historical performance and provenance."""
    inst = db.get(Instrument, instrument_id)
    if inst is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    exchange = db.get(Exchange, inst.exchange_id) if inst.exchange_id else None
    service = _service(db, settings)
    snap = await service.build_snapshot(inst, timeframe)
    fund = service.fundamentals_for(inst.id)
    score = compute_score(snap["values"], fund, stale=snap["stale"])
    signals = [
        {"name": key, "value": snap["values"].get(key)}
        for key in (
            "above_vwap", "vwap_cross_up", "macd_bullish_cross", "macd_bearish_cross",
            "ema9_21_bullish_cross", "ema20_above_ema50", "breakout_prev_day_high",
            "breakdown_prev_day_low", "opening_range_breakout", "higher_highs_higher_lows",
            "volume_spike", "bollinger_breakout",
        )
    ]
    daily_bars = list(db.scalars(
        select(PriceBar).where(
            PriceBar.instrument_id == inst.id, PriceBar.interval == "1d",
            PriceBar.validation_status == "VALID", PriceBar.is_synthetic.is_(False),
        ).order_by(PriceBar.timestamp.desc()).limit(60)
    ).all())[::-1]
    historical = {
        "bars": [
            {"timestamp": b.timestamp.isoformat(), "open": b.open, "high": b.high,
             "low": b.low, "close": b.close, "volume": b.volume, "source": b.source}
            for b in daily_bars
        ],
        "change_5d_pct": (
            round((daily_bars[-1].close / daily_bars[-6].close - 1.0) * 100.0, 3)
            if len(daily_bars) >= 6 and daily_bars[-6].close else None
        ),
        "change_20d_pct": (
            round((daily_bars[-1].close / daily_bars[-21].close - 1.0) * 100.0, 3)
            if len(daily_bars) >= 21 and daily_bars[-21].close else None
        ),
        "data_status": "cached" if daily_bars else "unavailable",
    }
    return {
        **snap,
        "exchange": exchange.code if exchange else "NSE",
        "sector": inst.sector,
        "fundamentals": fund,
        "score": score,
        "signals": signals,
        "historical": historical,
        "market_status": service.market_status(),
        "disclaimer": DISCLAIMER,
    }


@router.get("/scripts")
def list_preset_strategies():
    return {"strategies": PRESET_STRATEGIES, "fundamental_presets": FUNDAMENTAL_PRESETS}


# ---------------- Saved screens (user-scoped) ----------------


@router.get("/screens", response_model=list[SavedScreenOut])
def list_saved_screens(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    owner = _owner(ctx)
    rows = db.scalars(select(ScalperSavedScreen).where(
        ScalperSavedScreen.user_id == owner
    ).order_by(ScalperSavedScreen.created_at)).all()
    return [_screen_out(r) for r in rows]


@router.post("/screens", response_model=SavedScreenOut, status_code=201)
def create_saved_screen(
    payload: SavedScreenCreate, db: DbSession, ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    owner = _owner(ctx)
    count_conditions(payload.query)
    if db.scalar(select(ScalperSavedScreen.id).where(
        ScalperSavedScreen.user_id == owner, ScalperSavedScreen.name == payload.name
    )):
        raise HTTPException(status_code=409, detail="A screen with this name already exists")
    row = ScalperSavedScreen(
        id=new_uuid(), user_id=owner, name=payload.name, description=payload.description,
        query_json=payload.query.model_dump(), universe=payload.universe,
        timeframe=payload.timeframe, is_preset=False,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _screen_out(row)


@router.patch("/screens/{screen_id}", response_model=SavedScreenOut)
def update_saved_screen(
    screen_id: str, payload: SavedScreenUpdate, db: DbSession,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    row = _owned_screen(db, screen_id, _owner(ctx))
    changes = payload.model_dump(exclude_unset=True)
    if "query" in changes and changes["query"] is not None:
        count_conditions(payload.query)
        row.query_json = payload.query.model_dump()
    for key in ("name", "description", "universe", "timeframe"):
        if key in changes and changes[key] is not None:
            setattr(row, key, changes[key])
    db.commit()
    db.refresh(row)
    return _screen_out(row)


@router.delete("/screens/{screen_id}", status_code=204)
def delete_saved_screen(screen_id: str, db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    db.delete(_owned_screen(db, screen_id, _owner(ctx)))
    db.commit()


# ---------------- Watchlists (reuses existing Watchlist/WatchlistItem) ----------------


@router.get("/watchlists")
async def scalper_watchlists(db: DbSession, settings: SettingsDep, ctx: AuthContext = Depends(require_api_key)):
    owner = _owner(ctx)
    rows = db.scalars(
        select(Watchlist).where(Watchlist.user_id == owner, Watchlist.is_scalper.is_(True))
        .order_by(Watchlist.created_at)
    ).all()
    service = _service(db, settings)
    out = []
    for wl in rows:
        items = db.scalars(
            select(WatchlistItem).where(WatchlistItem.watchlist_id == wl.id)
            .order_by(WatchlistItem.pinned.desc(), WatchlistItem.created_at)
        ).all()
        instruments = {i.id: i for i in db.scalars(
            select(Instrument).where(Instrument.id.in_([it.instrument_id for it in items]))
        ).all()} if items else {}
        quotes, error = await service.fetch_quotes(list(instruments.values())) if instruments else ({}, None)
        enriched = []
        for item in items:
            inst = instruments.get(item.instrument_id)
            if inst is None:
                continue
            snap = await service.build_snapshot(inst, "5m", quote=quotes.get(inst.id), quote_error=error)
            enriched.append({
                "id": item.id, "instrument_id": item.instrument_id, "pinned": item.pinned,
                "note": item.note, "ticker": inst.ticker, "name": inst.name,
                "data_status": snap["data_status"], "stale": snap["stale"],
                "observed_at": snap["observed_at"], "values": snap["values"],
                "score": compute_score(snap["values"], service.fundamentals_for(inst.id), stale=snap["stale"]),
            })
        out.append({
            "id": wl.id, "name": wl.name, "description": wl.description,
            "is_default": wl.is_default, "is_scalper": wl.is_scalper,
            "created_at": wl.created_at.isoformat(), "items": enriched,
        })
    return out


# ---------------- Alerts ----------------


@router.get("/alerts", response_model=list[AlertOut])
def list_alerts(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    owner = _owner(ctx)
    return [AlertOut.model_validate(r) for r in db.scalars(
        select(ScalperAlert).where(ScalperAlert.user_id == owner).order_by(ScalperAlert.created_at.desc())
    ).all()]


@router.post("/alerts", response_model=AlertOut, status_code=201)
def create_alert(payload: AlertCreate, db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    owner = _owner(ctx)
    if payload.instrument_id and db.get(Instrument, payload.instrument_id) is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    row = ScalperAlert(id=new_uuid(), user_id=owner, **payload.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return AlertOut.model_validate(row)


@router.patch("/alerts/{alert_id}", response_model=AlertOut)
def update_alert(
    alert_id: str, payload: AlertUpdate, db: DbSession, ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    row = _owned_alert(db, alert_id, _owner(ctx))
    for key, value in payload.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(row, key, value)
    db.commit()
    db.refresh(row)
    return AlertOut.model_validate(row)


@router.delete("/alerts/{alert_id}", status_code=204)
def delete_alert(alert_id: str, db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    db.delete(_owned_alert(db, alert_id, _owner(ctx)))
    db.commit()


@router.get("/alerts/events", response_model=list[AlertEventOut])
def list_alert_events(
    db: DbSession, limit: int = Query(default=50, ge=1, le=200),
    ctx: AuthContext = Depends(require_api_key),
):
    owner = _owner(ctx)
    rows = db.scalars(
        select(ScalperAlertEvent).where(ScalperAlertEvent.user_id == owner)
        .order_by(ScalperAlertEvent.observed_at.desc()).limit(limit)
    ).all()
    return [AlertEventOut.model_validate(r) for r in rows]


@router.post("/alerts/evaluate")
async def evaluate_alerts(
    db: DbSession, settings: SettingsDep,
    watchlist_id: str | None = None,
    ctx: AuthContext = Depends(require_api_key),
):
    """Run one rate-limit-aware evaluation pass over the user's monitored instruments."""
    owner = _owner(ctx)
    alert_rows = db.scalars(select(ScalperAlert).where(
        ScalperAlert.user_id == owner, ScalperAlert.enabled.is_(True)
    )).all()
    instrument_ids = {a.instrument_id for a in alert_rows if a.instrument_id}
    if watchlist_id:
        _owned_watchlist(db, watchlist_id, owner)
        instrument_ids.update(db.scalars(
            select(WatchlistItem.instrument_id).where(WatchlistItem.watchlist_id == watchlist_id)
        ).all())
    instruments = (
        list(db.scalars(select(Instrument).where(Instrument.id.in_(instrument_ids))).all())
        if instrument_ids else []
    )
    service = _service(db, settings)
    quotes, error = await service.fetch_quotes(instruments) if instruments else ({}, None)
    snapshots = [
        await service.build_snapshot(inst, "5m", quote=quotes.get(inst.id), quote_error=error)
        for inst in instruments
    ]
    triggered = process_alerts(db, settings, snapshots, user_id=owner)
    return {"evaluated": len(snapshots), "triggered_count": len(triggered), "triggered": triggered, "error": error}


# ---------------- Operator fundamentals dataset ----------------


@router.post("/fundamentals/import")
def import_scalper_fundamentals(
    payload: FundamentalsImportRequest, db: DbSession, ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.SETTINGS_MANAGE)
    return import_fundamentals_csv(
        db, payload.csv, source=payload.source,
        source_url=payload.source_url, last_updated_at=payload.last_updated_at,
    )


@router.get("/fundamentals")
def get_fundamentals(
    db: DbSession, q: str | None = None, limit: int = Query(default=50, ge=1, le=200),
):
    query = (
        select(InstrumentFundamentals, Instrument.ticker, Exchange.code)
        .join(Instrument, Instrument.id == InstrumentFundamentals.instrument_id)
        .outerjoin(Exchange, Exchange.id == Instrument.exchange_id)
    )
    if q:
        query = query.where(Instrument.ticker.ilike(f"%{q.strip()}%"))
    rows = db.execute(query.limit(limit)).all()
    return [
        {
            "ticker": ticker, "exchange": code, "source": row.source,
            "source_url": row.source_url, "last_updated_at": row.last_updated_at.isoformat(),
            **{k: getattr(row, k) for k in (
                "market_cap_cr", "profit_growth_5y", "sales_growth_5y",
                "avg_roe_5y", "avg_opm_5y", "debt_to_equity",
                "promoter_holding", "fii_holding", "dii_holding", "peg_ratio",
            )},
        }
        for row, ticker, code in rows
    ]
