"""Price ingestion into price_bars using authorized providers."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.prices import PriceProvider, get_price_provider
from app.core.config import Settings
from app.core.logging import sanitize_log_text
from app.db.base import utcnow
from app.core.errors import ConnectorUnavailable, ValidationFailure
from app.models.market import Exchange, Instrument, PriceBar, PriceProviderRun
from app.services.market_quality import (
    assess_bar,
    exchange_timezone,
    record_price_issue,
    trading_date_for,
)
from app.services.trading_calendar import TradingCalendar

EXCHANGE_SUFFIX = {"NSE": ".NS", "BSE": ".BO"}


def yahoo_symbol_for(instrument: Instrument, exchange_code: str) -> str | None:
    """Map an instrument to its Yahoo symbol.

    Indices keep their caret symbol (^NSEI) with no exchange suffix; US equities
    have no suffix; NSE/BSE equities get .NS/.BO. Anything else requires an
    explicit provider symbol.
    """
    symbols = instrument.provider_symbols or {}
    if symbols.get("yahoo"):
        return str(symbols["yahoo"])
    meta = instrument.meta or {}
    if meta.get("yahoo_symbol"):
        return str(meta["yahoo_symbol"])
    ticker = instrument.ticker.strip()
    if not ticker:
        return None
    if ticker.startswith("^"):
        return ticker
    if exchange_code in {"NASDAQ", "NYSE"}:
        return ticker
    if exchange_code in EXCHANGE_SUFFIX:
        return f"{ticker}{EXCHANGE_SUFFIX[exchange_code]}"
    return None


def angelone_symbol_for(instrument: Instrument, exchange_code: str) -> str | None:
    """Build Angel One provider symbol: angelone:{EXCHANGE}:{TOKEN}:{TRADINGSYMBOL}.

    Uses explicit provider_symbols mapping when present. No hardcoded tokens.
    """
    symbols = instrument.provider_symbols or {}
    cfg = symbols.get("angelone") if isinstance(symbols.get("angelone"), dict) else {}
    token = symbols.get("angelone_token") or cfg.get("token")
    tradingsymbol = symbols.get("angelone_symbol") or cfg.get("symbol") or symbols.get("angelone_tradingsymbol")
    exch = (exchange_code or "").upper()
    if token and tradingsymbol and exch in {"NSE", "BSE"}:
        return f"angelone:{exch}:{token}:{tradingsymbol}"
    # allow resolving later via master by returning a resolvable marker
    if exch in {"NSE", "BSE"}:
        # tradingsymbol may be resolved from master; token required
        if token:
            return f"angelone:{exch}:{token}:{tradingsymbol or instrument.ticker.upper()}"
    return None


def provider_symbol_for(instrument: Instrument, exchange_code: str, provider_key: str) -> str | None:
    if provider_key == "angelone":
        return angelone_symbol_for(instrument, exchange_code)
    if provider_key == "yahoo":
        return yahoo_symbol_for(instrument, exchange_code)
    # Generic/custom providers: explicit per-provider mapping wins; otherwise
    # address the instrument by its ticker (the common convention).
    symbols = instrument.provider_symbols or {}
    explicit = symbols.get(provider_key)
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    if isinstance(explicit, dict) and explicit.get("symbol"):
        return str(explicit["symbol"])
    ticker = (instrument.ticker or "").strip()
    return ticker or None


class PriceIngestionService:
    def __init__(self, db: Session, settings: Settings, provider: PriceProvider | None = None):
        self.db = db
        self.settings = settings
        self.provider = provider or get_price_provider("yahoo")
        self.last_records_received = 0
        self.last_records_stored = 0

    async def fetch_and_store(
        self,
        instrument: Instrument,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        interval: str = "1d",
    ) -> int:
        started = utcnow()
        tick = time.perf_counter()
        exchange = self.db.get(Exchange, instrument.exchange_id) if instrument.exchange_id else None
        symbol = yahoo_symbol_for(instrument, exchange.code if exchange else "")
        status = "failed"
        error = None
        try:
            stored = await self._fetch_and_store(instrument, start=start, end=end, interval=interval)
            status = "success" if stored else "no_new_data"
            return stored
        except Exception as exc:
            self.db.rollback()
            error = str(sanitize_log_text(exc))[:2000]
            raise
        finally:
            finished = utcnow()
            run = PriceProviderRun(
                provider_key=self.provider.key,
                instrument_id=instrument.id,
                symbol=symbol,
                status=status,
                started_at=started,
                finished_at=finished,
                duration_ms=max(0, int((time.perf_counter() - tick) * 1000)),
                records_received=self.last_records_received,
                records_stored=self.last_records_stored,
                error=error,
                capabilities=self.provider.capabilities.__dict__,
            )
            try:
                self.db.add(run)
                self.db.commit()
            except Exception:
                self.db.rollback()
                # Preserve the provider result/error even if operational history
                # cannot be recorded; the API caller still gets the true result.

    async def _fetch_and_store(
        self,
        instrument: Instrument,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        interval: str = "1d",
    ) -> int:
        exchange = self.db.get(Exchange, instrument.exchange_id)
        exchange_code = exchange.code if exchange else ""
        symbol = provider_symbol_for(instrument, exchange_code, self.provider.key)
        if not symbol and self.provider.key == "yahoo":
            symbol = yahoo_symbol_for(instrument, exchange_code)
        if not symbol:
            hint = "Set provider_symbols.angelone_token/angelone_symbol" if self.provider.key == "angelone" else "Set metadata.yahoo_symbol or provide a CSV import"
            raise ConnectorUnavailable(
                f"No price symbol mapping for {instrument.ticker} on {exchange_code or 'unknown'} ({self.provider.key}). {hint}."
            )
        points = await self.provider.fetch_ohlcv(
            symbol,
            interval=interval,
            start=start or datetime.now(timezone.utc) - timedelta(days=365),
            end=end or datetime.now(timezone.utc),
        )
        self.last_records_received = len(points)
        if not points:
            raise ValidationFailure(f"Provider returned no price data for {symbol}")

        def stamp_key(value: datetime) -> str:
            aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            return aware.astimezone(timezone.utc).isoformat()

        existing = {
            stamp_key(ts)
            for ts in self.db.scalars(
                select(PriceBar.timestamp).where(
                    PriceBar.instrument_id == instrument.id, PriceBar.interval == interval
                )
            ).all()
        }
        tz = exchange_timezone(self.db, instrument)
        calendar = TradingCalendar.for_instrument(self.db, instrument)
        previous_close = self.db.scalar(
            select(PriceBar.close)
            .where(PriceBar.instrument_id == instrument.id, PriceBar.interval == interval)
            .order_by(PriceBar.timestamp.desc())
            .limit(1)
        )
        stored = 0
        for point in points:
            stamp = point.timestamp if point.timestamp.tzinfo else point.timestamp.replace(tzinfo=timezone.utc)
            key = stamp_key(stamp)
            if key in existing:
                continue
            bar_date = trading_date_for(stamp, tz)
            status, flags, issues = assess_bar(
                open_=point.open,
                high=point.high,
                low=point.low,
                close=point.close,
                volume=point.volume,
                adj_close=point.adj_close,
                timestamp=stamp,
                trading_date=bar_date,
                previous_close=previous_close,
                is_trading_session=calendar.is_session(bar_date),
                jump_threshold=self.settings.price_jump_suspect_threshold,
            )
            if status == "REJECTED":
                for issue in issues:
                    if issue.severity == "REJECT":
                        record_price_issue(
                            self.db,
                            instrument_id=instrument.id,
                            source=self.provider.key,
                            provider_timestamp=stamp,
                            issue=issue,
                            row_data={
                                "open": point.open, "high": point.high, "low": point.low,
                                "close": point.close, "volume": point.volume, "symbol": symbol,
                            },
                        )
                continue
            for issue in issues:
                if issue.severity == "SUSPECT":
                    record_price_issue(
                        self.db,
                        instrument_id=instrument.id,
                        source=self.provider.key,
                        provider_timestamp=stamp,
                        issue=issue,
                        row_data={"close": point.close, "previous_close": previous_close},
                    )
            self.db.add(
                PriceBar(
                    instrument_id=instrument.id,
                    interval=interval,
                    timestamp=stamp,
                    open=point.open,
                    high=point.high,
                    low=point.low,
                    close=point.close,
                    adj_close=point.adj_close,
                    volume=point.volume,
                    currency=instrument.currency,
                    source=self.provider.key,
                    is_synthetic=False,
                    collected_at=utcnow(),
                    trading_date=bar_date,
                    adjustment_method="auto_adjust",
                    validation_status=status,
                    quality_flags=flags,
                    meta={
                        "symbol": symbol,
                        "capabilities": self.provider.capabilities.__dict__,
                        "provider_note": "Unofficial delayed endpoint" if self.provider.key == "yahoo" else None,
                    },
                )
            )
            existing.add(key)
            previous_close = point.close
            stored += 1
        self.db.commit()
        self.last_records_stored = stored
        return stored
