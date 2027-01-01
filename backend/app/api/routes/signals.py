"""Market Signals API: simple beginner-friendly labels over real Angel One data.

This is intentionally separate from the advanced Scalper Mode. It reuses the
same Angel One client/master, rate-gated market service, indicators and
watchlist tables — no duplicate market-data stack.

Research only: no orders, no brokerage, no fabricated constituents or prices.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select

from app.api.deps import DbSession, SettingsDep
from app.api.routes.user import _owned_watchlist, _owner
from app.core.rbac import Permission, require_permission
from app.core.security import AuthContext, require_api_key
from app.db.base import new_uuid
from app.models.market import Exchange, Instrument, PriceBar
from app.models.signals import IndexConstituent
from app.models.user import WatchlistItem
from app.schemas.signals import ConstituentImportRequest, SignalFeedRequest
from app.services.scalper.market import ScalperMarketService
from app.services.signals import (
    INDICATOR_GUIDE,
    LABEL_EXPLANATIONS,
    LABEL_TONE,
    SIGNAL_LABELS,
    classify_signal,
    signal_history,
)

router = APIRouter(prefix="/signals", tags=["market-signals"], dependencies=[Depends(require_api_key)])

DISCLAIMER = (
    "Market Signals are research-only explanations of available price and volume data. "
    "They are not buy/sell recommendations, do not predict returns, and never place orders. "
    "Labels require multiple agreeing confirmations; when data is missing or stale the signal is withheld."
)

# Canonical universe code -> (dataset index_code, default exchange, display name).
INDEX_UNIVERSES: dict[str, dict[str, str]] = {
    "nifty50": {"code": "NIFTY50", "exchange": "NSE", "name": "NIFTY 50"},
    "niftynext50": {"code": "NIFTYNEXT50", "exchange": "NSE", "name": "NIFTY Next 50"},
    "nifty100": {"code": "NIFTY100", "exchange": "NSE", "name": "NIFTY 100"},
    "nifty200": {"code": "NIFTY200", "exchange": "NSE", "name": "NIFTY 200"},
    "nifty500": {"code": "NIFTY500", "exchange": "NSE", "name": "NIFTY 500"},
    "banknifty": {"code": "BANKNIFTY", "exchange": "NSE", "name": "NIFTY Bank"},
    "sensex": {"code": "SENSEX", "exchange": "BSE", "name": "BSE SENSEX"},
    "bse100": {"code": "BSE100", "exchange": "BSE", "name": "BSE 100"},
    "bse200": {"code": "BSE200", "exchange": "BSE", "name": "BSE 200"},
    "bse500": {"code": "BSE500", "exchange": "BSE", "name": "BSE 500"},
}

LABEL_RANK = {
    "Strong Momentum": 0,
    "Breakout Watch": 1,
    "Breakdown Watch": 2,
    "Bullish": 3,
    "High Volatility": 4,
    "Sideways": 5,
    "Bearish": 6,
    "Neutral": 7,
    "Unavailable": 8,
}


# ---------------- configuration ----------------


@router.get("/config")
def signals_config(db: DbSession):
    counts_rows = db.execute(
        select(
            IndexConstituent.index_code,
            IndexConstituent.exchange,
            func.count(),
            func.max(IndexConstituent.dataset_date),
            func.max(IndexConstituent.dataset_source),
        ).group_by(IndexConstituent.index_code, IndexConstituent.exchange)
    ).all()
    availability = {
        code: {
            "index_code": code,
            "exchange": ex,
            "count": cnt,
            "dataset_date": str(ds) if ds else None,
            "dataset_source": src,
            "loaded": cnt > 0,
        }
        for code, ex, cnt, ds, src in counts_rows
    }
    universes = [
        {
            "key": key,
            "index_code": meta["code"],
            "exchange": meta["exchange"],
            "name": meta["name"],
            "requires_dataset": True,
            "dataset": availability.get(meta["code"]),
        }
        for key, meta in INDEX_UNIVERSES.items()
    ]
    return {
        "disclaimer": DISCLAIMER,
        "labels": [
            {"label": label, "tone": LABEL_TONE[label], "explanation": LABEL_EXPLANATIONS[label]}
            for label in SIGNAL_LABELS
        ],
        "indicator_guide": INDICATOR_GUIDE,
        "universes": universes,
        "exchange_options": [
            {"value": "NSE", "label": "NSE"},
            {"value": "BSE", "label": "BSE"},
            {"value": "ALL", "label": "NSE + BSE"},
        ],
        "timeframes": ["1m", "3m", "5m", "15m", "30m", "1h", "1d"],
        "data_statuses": {
            "live": "Fresh quote/candle within 30 seconds",
            "delayed": "Quote received within 5 minutes",
            "cached": "Previously retrieved real bars; no fresh quote",
            "stale": "Too old for a reliable signal",
            "unavailable": "No real data; nothing fabricated",
        },
        "constituents_note": (
            "Angel One does not supply index constituent lists. Index universes become available "
            "only after an administrator imports a dated, attributed constituent CSV. Until then use "
            "'All available stocks', a custom watchlist or individually selected stocks."
        ),
    }


# ---------------- universe resolution ----------------


def _base_indian_query(exchange_scope: str):
    query = (
        select(Instrument, Exchange)
        .join(Exchange, Exchange.id == Instrument.exchange_id)
        .where(
            Instrument.is_active.is_(True),
            Exchange.code.in_(["NSE", "BSE"]),
            Instrument.ticker.not_like("^%"),
        )
    )
    if exchange_scope in {"NSE", "BSE"}:
        query = query.where(Exchange.code == exchange_scope)
    return query


def _resolve_universe(
    db: DbSession,
    payload: SignalFeedRequest,
    owner: str,
) -> tuple[list[tuple[Instrument, Exchange]], dict[str, Any]]:
    """Return (instruments, meta). Never fabricates instruments or constituents."""
    universe = (payload.universe or "all").strip().lower()
    meta: dict[str, Any] = {"universe": universe, "dataset": None, "deduped_dual_listings": 0}

    if universe == "watchlist":
        if not payload.watchlist_id:
            raise HTTPException(status_code=400, detail="Select a watchlist for the watchlist universe")
        _owned_watchlist(db, payload.watchlist_id, owner)
        rows = db.execute(
            _base_indian_query(payload.exchange)
            .join(WatchlistItem, WatchlistItem.instrument_id == Instrument.id)
            .where(WatchlistItem.watchlist_id == payload.watchlist_id)
            .order_by(WatchlistItem.pinned.desc(), Instrument.ticker)
        ).all()
        return [(i, e) for i, e in rows], meta

    if universe == "selected":
        if not payload.instrument_ids:
            raise HTTPException(status_code=400, detail="Select at least one stock")
        rows = db.execute(
            _base_indian_query(payload.exchange).where(Instrument.id.in_(payload.instrument_ids))
        ).all()
        # Preserve the user's selection order.
        order = {iid: idx for idx, iid in enumerate(payload.instrument_ids)}
        rows = sorted(rows, key=lambda pair: order.get(pair[0].id, 10**9))
        return [(i, e) for i, e in rows], meta

    if universe in INDEX_UNIVERSES:
        index_code = INDEX_UNIVERSES[universe]["code"]
        constituents = list(db.scalars(
            select(IndexConstituent).where(IndexConstituent.index_code == index_code)
        ).all())
        if not constituents:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"The {INDEX_UNIVERSES[universe]['name']} constituent dataset has not been imported yet. "
                    "An administrator can import a dated, attributed CSV via /signals/constituents/import."
                ),
            )
        meta["dataset"] = {
            "index_code": index_code,
            "date": max(c.dataset_date for c in constituents).isoformat(),
            "source": next((c.dataset_source for c in constituents if c.dataset_source), None),
            "constituents": len(constituents),
        }
        symbols = {c.symbol.upper().removesuffix("-EQ") for c in constituents}
        # An index belongs to its canonical exchange (SENSEX -> BSE, NIFTY -> NSE);
        # the global exchange filter must not hide that index's constituents.
        index_exchange = INDEX_UNIVERSES[universe]["exchange"]
        rows = db.execute(
            _base_indian_query(index_exchange)
            .where(func.upper(Instrument.ticker).in_(symbols))
        ).all()
        found = {(inst.ticker.upper(), ex.code) for inst, ex in rows}
        meta["matched_instruments"] = len(rows)
        meta["missing_instruments"] = len(symbols) - len({t for t, _ in found})
        return [(i, e) for i, e in rows], meta

    # Default: all registered NSE/BSE equities.
    rows = list(db.execute(_base_indian_query(payload.exchange)).all())
    if payload.exchange == "ALL":
        # Avoid showing the same company twice by default; prefer the NSE listing.
        # Users can explicitly choose BSE in the exchange selector.
        best: dict[str, tuple[Instrument, Exchange]] = {}
        for inst, ex in rows:
            key = inst.ticker.upper()
            current = best.get(key)
            if current is None or (current[1].code != "NSE" and ex.code == "NSE"):
                if current is not None:
                    meta["deduped_dual_listings"] += 1
                best[key] = (inst, ex)
            else:
                meta["deduped_dual_listings"] += 1
        rows = list(best.values())
    if payload.q:
        needle = payload.q.strip().lower()
        rows = [
            (i, e) for i, e in rows
            if needle in i.ticker.lower() or needle in (i.name or "").lower()
        ]
    return rows, meta


# ---------------- card evaluation ----------------


def _card(inst: Instrument, ex: Exchange, snap: dict[str, Any], signal: dict[str, Any]) -> dict[str, Any]:
    values = snap.get("values") or {}
    quote = snap.get("quote") or {}
    return {
        "instrument_id": inst.id,
        "ticker": inst.ticker,
        "name": inst.name,
        "exchange": ex.code,
        "sector": inst.sector,
        "ltp": values.get("ltp"),
        "open": quote.get("open"),
        "high": values.get("day_high"),
        "low": values.get("day_low"),
        "prev_close": quote.get("prev_close"),
        "pct_change": values.get("pct_change"),
        "gap_pct": values.get("gap_pct"),
        "volume": values.get("volume"),
        "relative_volume": values.get("relative_volume"),
        "label": signal["label"],
        "tone": signal["tone"],
        "confidence": signal["confidence"],
        "summary": signal["summary"],
        "reasons": signal["reasons"],
        "tags": signal["tags"],
        "confirmations": signal["confirmations"],
        "metrics": signal["metrics"],
        "data_status": snap["data_status"],
        "stale": snap["stale"],
        "observed_at": snap["observed_at"],
        "last_closed_candle_at": snap.get("last_closed_candle_at"),
        "error": snap.get("error"),
    }


def _sort_cards(cards: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    def num(card: dict[str, Any], *path: str) -> float | None:
        cur: Any = card
        for key in path:
            if not isinstance(cur, dict):
                return None
            cur = cur.get(key)
        try:
            return float(cur) if cur is not None else None
        except (TypeError, ValueError):
            return None

    def key(card: dict[str, Any]):
        if sort == "gainers":
            v = num(card, "pct_change")
            return (v is None, -(v or 0.0))
        if sort == "losers":
            v = num(card, "pct_change")
            return (v is None, v if v is not None else 0.0)
        if sort == "volume":
            v = num(card, "volume")
            return (v is None, -(v or 0.0))
        if sort == "momentum":
            v = num(card, "pct_change")
            return (v is None, -abs(v or 0.0))
        if sort == "volatility":
            v = num(card, "metrics", "atr_pct")
            return (v is None, -(v or 0.0))
        if sort == "updated":
            return (card.get("observed_at") is None, card.get("observed_at") or "")
        if sort == "ticker":
            return (False, card.get("ticker") or "")
        # signal (default): label rank, confidence, then momentum.
        rank = LABEL_RANK.get(card.get("label"), 9)
        conf = {"High": 0, "Medium": 1, "Low": 2}.get(card.get("confidence"), 3)
        pct = num(card, "pct_change") or 0.0
        return (rank, conf, -abs(pct))

    reverse = sort in {"ticker"}
    return sorted(cards, key=key, reverse=reverse)


async def _evaluate(
    db: DbSession,
    settings: SettingsDep,
    universe: list[tuple[Instrument, Exchange]],
    *,
    timeframe: str,
    scan_limit: int,
) -> tuple[list[dict[str, Any]], str | None, dict[str, int]]:
    scanned = universe[:scan_limit]
    service = ScalperMarketService(db, settings)
    quotes, quote_error = await service.fetch_quotes([inst for inst, _ in scanned])
    # One bulk fundamentals lookup (operator dataset) for market-cap filters.
    from app.models.scalper import InstrumentFundamentals

    fund_rows = db.scalars(
        select(InstrumentFundamentals).where(
            InstrumentFundamentals.instrument_id.in_([inst.id for inst, _ in scanned])
        )
    ).all() if scanned else []
    fund_by_instrument = {row.instrument_id: row for row in fund_rows}
    cards: list[dict[str, Any]] = []
    status_counts: dict[str, int] = {}
    for inst, ex in scanned:
        snap = await service.build_snapshot(
            inst, timeframe, quote=quotes.get(inst.id), quote_error=quote_error
        )
        signal = classify_signal(snap.get("values"), stale=snap["stale"], data_status=snap["data_status"])
        status_counts[snap["data_status"]] = status_counts.get(snap["data_status"], 0) + 1
        card = _card(inst, ex, snap, signal)
        fund = fund_by_instrument.get(inst.id)
        card["market_cap_cr"] = fund.market_cap_cr if fund else None
        cards.append(card)
    return cards, quote_error, status_counts


def _apply_feed_filters(cards: list[dict[str, Any]], payload: SignalFeedRequest) -> list[dict[str, Any]]:
    out = cards
    if payload.price_min is not None:
        out = [c for c in out if c.get("ltp") is not None and c["ltp"] >= payload.price_min]
    if payload.price_max is not None:
        out = [c for c in out if c.get("ltp") is not None and c["ltp"] <= payload.price_max]
    if payload.min_market_cap_cr is not None:
        out = [c for c in out if (c.get("market_cap_cr") or 0) >= payload.min_market_cap_cr]
    if payload.sector:
        needle = payload.sector.strip().lower()
        out = [c for c in out if needle in str(c.get("sector") or "").lower()]
    return out


def _label_matches(card: dict[str, Any], wanted: list[str]) -> bool:
    if not wanted:
        return True
    wanted_lower = {w.strip().lower() for w in wanted if w.strip()}
    if card["label"].lower() in wanted_lower:
        return True
    return any(tag.lower() in wanted_lower for tag in card.get("tags", []))


# ---------------- feed + overview ----------------


@router.post("/feed")
async def signal_feed(
    payload: SignalFeedRequest,
    db: DbSession,
    settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    owner = _owner(ctx)
    universe, universe_meta = _resolve_universe(db, payload, owner)
    if payload.q and universe_meta.get("universe") != "all":
        needle = payload.q.strip().lower()
        universe = [
            (i, e) for i, e in universe
            if needle in i.ticker.lower() or needle in (i.name or "").lower()
        ]

    cards, error, status_counts = await _evaluate(
        db, settings, universe, timeframe=payload.timeframe, scan_limit=payload.scan_limit
    )
    cards = _apply_feed_filters(cards, payload)
    cards = [c for c in cards if _label_matches(c, payload.labels)]
    cards = _sort_cards(cards, payload.sort)
    total = len(cards)
    page = cards[payload.offset : payload.offset + payload.limit]

    return {
        "items": page,
        "total": total,
        "limit": payload.limit,
        "offset": payload.offset,
        "universe_size": len(universe),
        "scanned": min(len(universe), payload.scan_limit),
        "scan_limit": payload.scan_limit,
        "truncated": len(universe) > payload.scan_limit,
        "universe_meta": universe_meta,
        "status_counts": status_counts,
        "market_status": ScalperMarketService(db, settings).market_status(),
        "error": error,
        "disclaimer": DISCLAIMER,
    }


@router.get("/overview")
async def signal_overview(
    db: DbSession,
    settings: SettingsDep,
    exchange: str = Query(default="NSE", pattern="^(NSE|BSE|ALL)$"),
    sample: int = Query(default=25, ge=5, le=60),
):
    payload = SignalFeedRequest(exchange=exchange, universe="all", scan_limit=sample, limit=sample)
    universe, meta = _resolve_universe(db, payload, owner="")  # all-universe needs no ownership
    cards, error, status_counts = await _evaluate(
        db, settings, universe, timeframe="5m", scan_limit=sample
    )
    ready = [c for c in cards if c["label"] != "Unavailable"]
    bullish = [c for c in ready if c["tone"] == "bull"]
    bearish = [c for c in ready if c["tone"] == "bear"]
    neutral = [c for c in ready if c["tone"] == "neutral"]
    by_label: dict[str, int] = {label: 0 for label in SIGNAL_LABELS}
    for c in cards:
        by_label[c["label"]] = by_label.get(c["label"], 0) + 1

    def brief(c: dict[str, Any]) -> dict[str, Any]:
        return {
            "instrument_id": c["instrument_id"], "ticker": c["ticker"], "name": c["name"],
            "exchange": c["exchange"], "ltp": c["ltp"], "pct_change": c["pct_change"],
            "label": c["label"], "tone": c["tone"], "confidence": c["confidence"],
            "data_status": c["data_status"],
        }

    top_bull = sorted(bullish, key=lambda c: -(c.get("pct_change") or 0))[:5]
    top_bear = sorted(bearish, key=lambda c: (c.get("pct_change") or 0))[:5]
    return {
        "market_status": ScalperMarketService(db, settings).market_status(),
        "sample_size": len(cards),
        "universe_size": len(universe),
        "exchange": exchange,
        "breadth": {
            "bullish": len(bullish),
            "bearish": len(bearish),
            "neutral": len(neutral),
            "unavailable": len(cards) - len(ready),
            "bullish_pct": round(100 * len(bullish) / len(ready), 1) if ready else None,
            "bearish_pct": round(100 * len(bearish) / len(ready), 1) if ready else None,
            "by_label": by_label,
        },
        "top_bullish": [brief(c) for c in top_bull],
        "top_bearish": [brief(c) for c in top_bear],
        "status_counts": status_counts,
        "error": error,
        "note": "Breadth is calculated only over the successfully scanned sample, not the full market.",
        "disclaimer": DISCLAIMER,
    }


# ---------------- individual stock simple detail ----------------


@router.get("/stock/{instrument_id}")
async def signal_stock_detail(
    instrument_id: str,
    db: DbSession,
    settings: SettingsDep,
    timeframe: str = Query(default="5m", pattern="^(1m|3m|5m|15m|30m|1h|1d)$"),
):
    inst = db.get(Instrument, instrument_id)
    if inst is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    exchange = db.get(Exchange, inst.exchange_id) if inst.exchange_id else None
    service = ScalperMarketService(db, settings)
    snap = await service.build_snapshot(inst, timeframe)
    signal = classify_signal(snap.get("values"), stale=snap["stale"], data_status=snap["data_status"])
    # build_snapshot already returns normalized candle dicts; convert once more
    # to Candle objects for the causal per-bar signal history.
    history = signal_history(
        service._to_candles(snap.get("candles", [])),
        snap.get("indicators") or {},
    )
    daily = list(db.scalars(
        select(PriceBar).where(
            PriceBar.instrument_id == inst.id, PriceBar.interval == "1d",
            PriceBar.validation_status == "VALID", PriceBar.is_synthetic.is_(False),
        ).order_by(PriceBar.timestamp.desc()).limit(60)
    ).all())[::-1]
    return {
        "instrument_id": inst.id,
        "ticker": inst.ticker,
        "name": inst.name,
        "exchange": exchange.code if exchange else "NSE",
        "sector": inst.sector,
        "timeframe": timeframe,
        "signal": signal,
        "snapshot": snap,
        "signal_history": history,
        "daily_bars": [
            {"timestamp": b.timestamp.isoformat(), "open": b.open, "high": b.high,
             "low": b.low, "close": b.close, "volume": b.volume}
            for b in daily
        ],
        "indicator_guide": INDICATOR_GUIDE,
        "disclaimer": DISCLAIMER,
    }


# ---------------- constituent dataset import (admin) ----------------


@router.get("/constituents/status")
def constituent_status(db: DbSession):
    rows = db.execute(
        select(
            IndexConstituent.index_code,
            IndexConstituent.exchange,
            func.count(),
            func.max(IndexConstituent.dataset_date),
            func.max(IndexConstituent.dataset_source),
            func.max(IndexConstituent.imported_at),
        ).group_by(IndexConstituent.index_code, IndexConstituent.exchange)
    ).all()
    return [
        {
            "index_code": code, "exchange": ex, "count": cnt,
            "dataset_date": str(ds) if ds else None, "dataset_source": src,
            "imported_at": imported.isoformat() if imported else None,
        }
        for code, ex, cnt, ds, src, imported in rows
    ]


@router.post("/constituents/import")
def import_constituents(
    payload: ConstituentImportRequest,
    db: DbSession,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.SETTINGS_MANAGE)
    reader = csv.DictReader(io.StringIO(payload.csv))
    fields = {(f or "").strip().lower() for f in (reader.fieldnames or [])}
    if not {"index_code", "exchange", "symbol"} <= fields:
        raise HTTPException(
            status_code=422,
            detail="CSV must include index_code, exchange and symbol columns (company_name optional).",
        )

    now = datetime.now(timezone.utc)
    touched_indices: set[str] = set()
    inserted = updated = instruments_created = 0
    skipped: list[str] = []
    exchange_cache = {ex.code: ex for ex in db.scalars(select(Exchange)).all()}

    if payload.replace_index:
        # Delete only indices present in the incoming file; collect first pass.
        incoming = list(reader)
        codes = {(r.get("index_code") or "").strip().upper() for r in incoming if r.get("index_code")}
        if codes:
            db.query(IndexConstituent).filter(IndexConstituent.index_code.in_(codes)).delete(
                synchronize_session=False
            )
        rows_iter = incoming
    else:
        rows_iter = list(reader)

    for raw in rows_iter:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        index_code = row.get("index_code", "").upper()
        exchange_code = row.get("exchange", "").upper()
        symbol = row.get("symbol", "").upper().removesuffix("-EQ")
        if not index_code or exchange_code not in {"NSE", "BSE"} or not symbol:
            skipped.append(f"{index_code or '?'}:{symbol or '?'}")
            continue
        touched_indices.add(index_code)
        existing = db.scalar(select(IndexConstituent).where(
            IndexConstituent.index_code == index_code,
            IndexConstituent.exchange == exchange_code,
            IndexConstituent.symbol == symbol,
        ))
        if existing is None:
            db.add(IndexConstituent(
                id=new_uuid(), index_code=index_code, exchange=exchange_code, symbol=symbol,
                company_name=row.get("company_name") or None,
                dataset_source=payload.dataset_source, dataset_url=payload.dataset_url,
                dataset_date=payload.dataset_date, imported_at=now,
            ))
            inserted += 1
        else:
            existing.company_name = row.get("company_name") or existing.company_name
            existing.dataset_source = payload.dataset_source
            existing.dataset_url = payload.dataset_url
            existing.dataset_date = payload.dataset_date
            existing.imported_at = now
            updated += 1

        # Make the constituent selectable/queryable as an Instrument (no prices fabricated).
        exchange = exchange_cache.get(exchange_code)
        if exchange is not None:
            instrument = db.scalar(select(Instrument).where(
                Instrument.exchange_id == exchange.id, Instrument.ticker == symbol
            ))
            if instrument is None:
                db.add(Instrument(
                    id=new_uuid(), exchange_id=exchange.id, ticker=symbol,
                    name=row.get("company_name") or symbol, country="IN", currency="INR",
                    is_active=True,
                ))
                instruments_created += 1

    db.commit()
    return {
        "inserted": inserted,
        "updated": updated,
        "instruments_created": instruments_created,
        "skipped_rows": skipped[:50],
        "skipped_count": len(skipped),
        "indices": sorted(touched_indices),
        "dataset_source": payload.dataset_source,
        "dataset_date": payload.dataset_date.isoformat(),
        "note": "Constituent membership is factual reference data; prices and signals still come only from real market data.",
    }
