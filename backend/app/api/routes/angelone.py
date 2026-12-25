"""Angel One SmartAPI status/management endpoints (backend-only secrets)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.core.security import require_api_key
from app.models.market import Exchange, Instrument
from app.services.angelone import (
    AngelOneAuthError,
    AngelOneError,
    get_angelone_client,
    get_angelone_master,
    get_angelone_stream,
)

router = APIRouter(prefix="/angelone", tags=["angelone"], dependencies=[Depends(require_api_key)])


@router.get("/status")
async def angelone_status(settings: SettingsDep):
    client = get_angelone_client(settings)
    stream = get_angelone_stream(settings)
    master = get_angelone_master()
    return {
        "provider": client.status(),
        "stream": stream.status(),
        "instrument_master": {"loaded_at": master.loaded_at.isoformat() if master.loaded_at else None, "tokens_loaded": master.count()},
        "notes": [
            "Angel One is the preferred Indian (NSE/BSE) market provider when configured.",
            "Credentials and tokens never leave the backend.",
            "Live stream requires ANGELONE_STREAM_ENABLED=true and a running backend process with websocket support.",
        ],
    }


@router.post("/instrument-master/refresh")
async def angelone_refresh_instrument_master(settings: SettingsDep):
    master = get_angelone_master()
    try:
        count = await master.refresh(force=True)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Instrument master refresh failed: {exc}") from exc
    return {"loaded_at": master.loaded_at.isoformat() if master.loaded_at else None, "tokens_loaded": count}


@router.post("/auth/check")
async def angelone_auth_check(settings: SettingsDep):
    client = get_angelone_client(settings)
    try:
        await client.ensure_session()
    except AngelOneAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except AngelOneError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return client.status()


@router.get("/resolve")
async def angelone_resolve(
    db: DbSession,
    settings: SettingsDep,
    ticker: str = Query(..., min_length=1),
    exchange: str = Query("NSE"),
):
    instrument = db.scalar(
        select(Instrument).join(Exchange, Exchange.id == Instrument.exchange_id).where(
            Instrument.ticker == ticker.upper().strip(),
            Exchange.code == exchange.upper().strip(),
        )
    )
    if instrument is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    master = get_angelone_master()
    if master.count() == 0:
        try:
            await master.refresh(force=False)
        except Exception:
            pass
    ex = db.get(Exchange, instrument.exchange_id)
    resolved = master.resolve(exchange=ex.code if ex else exchange, ticker=instrument.ticker, provider_symbols=instrument.provider_symbols or {})
    return {
        "ticker": instrument.ticker,
        "exchange": ex.code if ex else exchange,
        "resolved": bool(resolved),
        "token": resolved.token if resolved else None,
        "tradingsymbol": resolved.symbol if resolved else None,
        "name": resolved.name if resolved else None,
        "instrumenttype": resolved.instrumenttype if resolved else None,
        "provider_symbols": instrument.provider_symbols or {},
    }


@router.post("/map/{instrument_id}")
async def angelone_map_instrument(instrument_id: str, db: DbSession, settings: SettingsDep, force_refresh: bool = False):
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    exchange = db.get(Exchange, instrument.exchange_id) if instrument.exchange_id else None
    if exchange is None or exchange.code not in {"NSE", "BSE"}:
        raise HTTPException(status_code=400, detail="Angel One mapping supports NSE/BSE instruments only")
    master = get_angelone_master()
    if force_refresh or master.count() == 0:
        try:
            await master.refresh(force=force_refresh)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Instrument master refresh failed: {exc}") from exc
    resolved = master.resolve(exchange=exchange.code, ticker=instrument.ticker, provider_symbols=instrument.provider_symbols or {})
    if resolved is None:
        raise HTTPException(status_code=404, detail=f"No Angel One instrument token found for {instrument.ticker} on {exchange.code}")
    symbols = dict(instrument.provider_symbols or {})
    symbols["angelone"] = {"token": resolved.token, "symbol": resolved.symbol, "exchange": exchange.code, "name": resolved.name}
    symbols["angelone_token"] = resolved.token
    symbols["angelone_symbol"] = resolved.symbol
    instrument.provider_symbols = symbols
    meta = dict(instrument.meta or {})
    meta["angelone_mapped_at"] = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
    instrument.meta = meta
    db.commit()
    return {"instrument_id": instrument.id, "ticker": instrument.ticker, "exchange": exchange.code, "token": resolved.token, "tradingsymbol": resolved.symbol, "name": resolved.name}


@router.get("/quote/{instrument_id}")
async def angelone_quote(instrument_id: str, db: DbSession, settings: SettingsDep):
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    exchange = db.get(Exchange, instrument.exchange_id) if instrument.exchange_id else None
    if exchange is None or exchange.code not in {"NSE", "BSE"}:
        raise HTTPException(status_code=400, detail="Angel One quote supports NSE/BSE instruments only")
    symbols = instrument.provider_symbols or {}
    cfg = symbols.get("angelone") if isinstance(symbols.get("angelone"), dict) else {}
    token = symbols.get("angelone_token") or cfg.get("token")
    tradingsymbol = symbols.get("angelone_symbol") or cfg.get("symbol") or instrument.ticker
    if not token:
        raise HTTPException(status_code=409, detail="Instrument is not mapped to an Angel One token. Call /api/angelone/map/{instrument_id} first.")
    client = get_angelone_client(settings)
    try:
        data = await client.get_quote(exchange=exchange.code, symboltoken=str(token), tradingsymbol=str(tradingsymbol), mode="FULL")
    except AngelOneAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except AngelOneError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "instrument_id": instrument.id,
        "ticker": instrument.ticker,
        "exchange": exchange.code,
        "provider": "angelone",
        "token": str(token),
        "tradingsymbol": str(tradingsymbol),
        "fetched_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "quote": data,
        "data_quality": "live_snapshot" if data else "unavailable",
    }


@router.get("/stream/status")
async def angelone_stream_status(settings: SettingsDep):
    return get_angelone_stream(settings).status()
