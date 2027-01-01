"""Angel One backed intraday market data for Scalper Mode.

Uses the existing ``AngelOneClient``, instrument master, quote/candle methods
and (when enabled) WS v2 stream manager. Rate limits are respected with
in-process pacing and short-lived caches. No credentials or token values are
ever returned to callers. Missing or stale data is reported explicitly and
never fabricated.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Sequence
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import sanitize_log_text
from app.models.market import Exchange, Instrument, PriceBar
from app.services.angelone import (
    AngelOneAuthError,
    AngelOneClient,
    AngelOneError,
    AngelOneRateLimitError,
    EXCHANGE_TYPE,
    MODE_MAP,
    _now,
    get_angelone_client,
    get_angelone_master,
    get_angelone_stream,
    interval_max_days,
    normalize_interval,
    resolve_or_refresh_master,
)
from app.services.scalper.indicators import (
    Candle,
    aggregate_candles,
    compute_indicators,
    latest_snapshot,
)
from app.services.trading_calendar import TradingCalendar

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
INTERVAL_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "1d": 1440}
QUOTE_TTL_SECONDS = 10.0
CANDLE_TTL_SECONDS = 20.0
DAILY_CANDLE_TTL_SECONDS = 300.0
MAX_QUOTE_BATCH = 50  # SmartAPI /quote limit
LIVE_QUOTE_MAX_AGE_SECONDS = 30.0
DELAYED_QUOTE_MAX_AGE_SECONDS = 300.0
STALE_BAR_MAX_AGE_SECONDS = 24 * 3600  # intraday bars older than a day are stale


class ScalperDataUnavailable(RuntimeError):
    """Raised when no real Angel One data could be obtained."""


@dataclass
class _RateGate:
    min_interval: float
    _last: float = field(default=0.0, init=False)

    async def wait(self) -> None:
        now = time.monotonic()
        delay = self._last + self.min_interval - now
        if delay > 0:
            await asyncio.sleep(delay)
        self._last = time.monotonic()


class ScalperMarketService:
    def __init__(self, db: Session, settings: Settings):
        self.db = db
        self.settings = settings
        self.client: AngelOneClient = get_angelone_client(settings)
        self.master = get_angelone_master()
        self.stream = get_angelone_stream(settings)
        # SmartAPI caps: /quote 10 req/s, /getCandleData 2 req/s.
        paced = max(0.12, min(1.0, 1.0 / max(0.2, float(settings.angelone_rate_limit_per_second))))
        self._quote_gate = _RateGate(min_interval=max(0.12, min(paced, 0.5)))
        self._candle_gate = _RateGate(min_interval=max(0.55, min(paced * 2, 1.0)))
        self._quote_cache: dict[tuple[str, str], tuple[datetime, dict[str, Any]]] = {}
        self._candle_cache: dict[tuple[str, str, str], tuple[datetime, list[dict[str, Any]]]] = {}

    @property
    def usable(self) -> bool:
        return bool(self.settings.angelone_enabled and self.settings.angelone_configured)

    @staticmethod
    def exchange_code(instrument: Instrument, exchange: Exchange | None) -> str:
        return (exchange.code if exchange else "").upper() or "NSE"

    def _exchange_for(self, instrument: Instrument) -> Exchange | None:
        return self.db.get(Exchange, instrument.exchange_id) if instrument.exchange_id else None

    def market_status(self) -> dict[str, Any]:
        now = _now()
        local = now.astimezone(IST)
        exchange = self.db.scalar(select(Exchange).where(Exchange.code == "NSE"))
        calendar = TradingCalendar.for_exchange(self.db, exchange) if exchange else TradingCalendar()
        is_day = calendar.is_session(local.date())
        start = local.replace(hour=9, minute=15, second=0, microsecond=0)
        pre = local.replace(hour=9, minute=0, second=0, microsecond=0)
        end = local.replace(hour=15, minute=30, second=0, microsecond=0)
        if not is_day:
            state = "CLOSED_HOLIDAY_OR_WEEKEND" if calendar.has_explicit_calendar else "CLOSED_NON_TRADING_DAY"
        elif pre <= local < start:
            state = "PRE_OPEN"
        elif start <= local <= end:
            state = "OPEN"
        elif local > end:
            state = "POST_CLOSE"
        else:
            state = "CLOSED"
        return {
            "state": state,
            "is_open": state == "OPEN",
            "is_trading_day": is_day,
            "timezone": "Asia/Kolkata",
            "local_time": local.isoformat(),
            "calendar_source": "official" if calendar.has_explicit_calendar else "weekday_fallback",
            "calendar_verified": calendar.has_verified_coverage(local.date(), local.date()),
            "session_start_local": "09:15",
            "session_end_local": "15:30",
        }

    async def _with_reauth(self, fn: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
        """Call an authenticated SmartAPI method, re-logging in once on auth failure."""
        try:
            return await fn()
        except (AngelOneAuthError, AngelOneError) as exc:
            text = str(sanitize_log_text(exc)).lower()
            auth_failure = isinstance(exc, AngelOneAuthError) or any(
                s in text for s in ("401", "403", "token", "session", "unauthorized")
            )
            if not auth_failure:
                raise
            logger.warning("angelone.scalper.reauth attempt=1")
            self.client._session = None
            await self.client.login()
            return await fn()

    @staticmethod
    def _num(payload: dict[str, Any], *keys: str) -> float | None:
        lower = {str(k).lower(): v for k, v in payload.items()}
        for key in keys:
            val = lower.get(key.lower())
            if val is None:
                continue
            try:
                num = float(val)
                if num == num and abs(num) != float("inf"):
                    return num
            except (TypeError, ValueError):
                continue
        return None

    @staticmethod
    def _normalize_quote(raw: dict[str, Any]) -> dict[str, Any]:
        ltp = ScalperMarketService._num(raw, "last_traded_price", "ltp", "lastPrice")
        open_ = ScalperMarketService._num(raw, "open", "open_price_of_the_day", "openPrice")
        high = ScalperMarketService._num(raw, "high", "high_price_of_the_day", "highPrice")
        low = ScalperMarketService._num(raw, "low", "low_price_of_the_day", "lowPrice")
        close = ScalperMarketService._num(raw, "close", "closed_price", "closePrice") or ltp
        prev_close = ScalperMarketService._num(
            raw, "previous_close", "prev_close", "prevClosePrice", "closed_price", "close"
        )
        volume = ScalperMarketService._num(raw, "volume_trade_for_the_day", "volume", "tradeVolume")
        return {
            "ltp": ltp,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "prev_close": prev_close,
            "volume": volume,
            "average_traded_price": ScalperMarketService._num(raw, "average_traded_price", "averagePrice"),
            "last_traded_quantity": ScalperMarketService._num(raw, "last_traded_quantity", "lastTradeQty"),
            "total_buy_quantity": ScalperMarketService._num(raw, "total_buy_quantity", "totalBuyQty"),
            "total_sell_quantity": ScalperMarketService._num(raw, "total_sell_quantity", "totalSellQty"),
            "open_interest": ScalperMarketService._num(raw, "open_interest", "openInterest"),
            "depth": raw.get("depth") or raw.get("marketDepth"),
            "exchange_timestamp": raw.get("exchange_timestamp") or raw.get("last_traded_timestamp"),
            "raw_fields": sorted(str(k) for k in raw.keys())[:40],
        }

    async def resolve_token(self, instrument: Instrument, exchange: Exchange | None) -> tuple[str, str] | None:
        ex = self.exchange_code(instrument, exchange)
        if ex not in {"NSE", "BSE"}:
            return None
        token = await resolve_or_refresh_master(
            exchange=ex,
            ticker=instrument.ticker,
            provider_symbols=instrument.provider_symbols,
        )
        if token is None:
            return None
        return ex, token.token

    async def _cached_ws_ticks(self) -> dict[tuple[str, str], dict[str, Any]]:
        """Map WS ticks (exchange_type, token) -> normalized quote when enabled."""
        if not self.settings.angelone_stream_enabled or not self.stream.connected:
            return {}
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for tick in self.stream.latest_ticks():
            ex_type = int(tick.get("exchange_type") or 0)
            token = str(tick.get("token") or "")
            ex = {1: "NSE", 3: "BSE"}.get(ex_type)
            if ex and token:
                out[(ex, token)] = self._normalize_quote(tick)
        return out

    async def fetch_quotes(
        self, instruments: Sequence[Instrument], *, force: bool = False
    ) -> tuple[dict[str, dict[str, Any]], str | None]:
        """Fetch FULL quotes in batches of <=50 tokens. Returns (instrument_id -> quote, error)."""
        if not self.usable:
            return {}, "Angel One is not configured or disabled"
        ws_ticks = await self._cached_ws_ticks()
        now = _now()
        resolved: dict[str, tuple[str, str]] = {}
        for inst in instruments:
            key = (self.exchange_code(inst, self._exchange_for(inst)), inst.ticker.upper())
            if key in ws_ticks:
                resolved[inst.id] = key
                continue
            found = await self.resolve_token(inst, self._exchange_for(inst))
            if found:
                resolved[inst.id] = found
        quotes: dict[str, dict[str, Any]] = {}
        unresolved: list[str] = []
        by_exchange: dict[str, list[tuple[str, str]]] = {}
        for instrument_id, (ex, token) in resolved.items():
            cached = self._quote_cache.get((ex, token))
            if not force and cached and (now - cached[0]).total_seconds() < QUOTE_TTL_SECONDS:
                quotes[instrument_id] = cached[1]
                continue
            if (ex, token) in ws_ticks:
                quotes[instrument_id] = ws_ticks[(ex, token)]
                continue
            by_exchange.setdefault(ex, []).append((instrument_id, token))

        error: str | None = None
        for ex, items in by_exchange.items():
            for start in range(0, len(items), MAX_QUOTE_BATCH):
                chunk = items[start : start + MAX_QUOTE_BATCH]
                tokens = [token for _, token in chunk]
                try:
                    await self._quote_gate.wait()
                    data = await self._with_reauth(
                        lambda ex=ex, tokens=tokens: self.client.get_quote(
                            exchange=ex, symboltoken="", tradingsymbol="",
                            mode="FULL", symboltokens=tokens,
                        )
                    )
                except AngelOneRateLimitError:
                    error = "Angel One quote rate limit reached; retry shortly"
                    break
                except Exception as exc:
                    error = str(sanitize_log_text(exc))[:200]
                    break
                fetched = ((data.get("data") or {}).get("fetched") or [])
                by_token: dict[str, dict[str, Any]] = {}
                for row in fetched:
                    tok = str(row.get("symboltoken") or row.get("token") or "")
                    if tok:
                        by_token[tok] = self._normalize_quote(row)
                for instrument_id, token in chunk:
                    q = by_token.get(token)
                    if q and q.get("ltp") is not None:
                        q["symboltoken"] = token
                        q["exchange"] = ex
                        q["observed_at"] = now.isoformat()
                        q["source"] = "angelone_ws" if (ex, token) in ws_ticks else "angelone_rest"
                        self._quote_cache[(ex, token)] = (now, q)
                        quotes[instrument_id] = q
                    else:
                        unresolved.append(instrument_id)
            if error:
                break
        if not quotes and error is None:
            error = "No Angel One quote data returned"
        return quotes, error

    async def fetch_candles(
        self,
        instrument: Instrument,
        exchange: Exchange | None,
        timeframe: str,
        *,
        days: int | None = None,
        force: bool = False,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Return real closed candles from Angel One (or explicitly labeled stored bars)."""
        interval = normalize_interval(timeframe)
        ex = self.exchange_code(instrument, exchange)
        if ex not in {"NSE", "BSE"}:
            return [], "Angel One supports NSE/BSE market data only"
        if not self.usable or not self.settings.angelone_historical_enabled:
            return self._stored_bars(instrument, timeframe), "Angel One historical data is disabled or unconfigured"
        found = await self.resolve_token(instrument, exchange)
        if found is None:
            return self._stored_bars(instrument, timeframe), "Symbol not found in Angel One instrument master"
        _, token = found
        cache_key = (ex, token, timeframe)
        cached = self._candle_cache.get(cache_key)
        ttl = DAILY_CANDLE_TTL_SECONDS if timeframe == "1d" else CANDLE_TTL_SECONDS
        if not force and cached and (_now() - cached[0]).total_seconds() < ttl:
            return cached[1], None
        to_dt = _now()
        lookback = min(days or interval_max_days(interval), interval_max_days(interval))
        from_dt = to_dt - timedelta(days=lookback)
        try:
            await self._candle_gate.wait()
            rows = await self._with_reauth(
                lambda: self.client.get_candles(
                    exchange=ex, symboltoken=token, interval=interval,
                    from_dt=from_dt, to_dt=to_dt,
                )
            )
        except AngelOneRateLimitError:
            return self._stored_bars(instrument, timeframe), "Angel One candle rate limit reached"
        except Exception as exc:
            return self._stored_bars(instrument, timeframe), str(sanitize_log_text(exc))[:200]
        if not rows:
            return self._stored_bars(instrument, timeframe), "Angel One returned no candles"
        self._candle_cache[cache_key] = (_now(), rows)
        return rows, None

    def _stored_bars(self, instrument: Instrument, timeframe: str) -> list[dict[str, Any]]:
        """Last resort: previously ingested real bars, provenance preserved."""
        interval = timeframe if timeframe in INTERVAL_MINUTES else "1d"
        rows = list(self.db.scalars(
            select(PriceBar)
            .where(
                PriceBar.instrument_id == instrument.id,
                PriceBar.interval == interval,
                PriceBar.validation_status == "VALID",
                PriceBar.is_synthetic.is_(False),
            )
            .order_by(PriceBar.timestamp.desc())
            .limit(400)
        ).all())[::-1]
        return [
            {
                "timestamp": r.timestamp,
                "open": float(r.open), "high": float(r.high),
                "low": float(r.low), "close": float(r.close),
                "volume": float(r.volume) if r.volume is not None else None,
                "source": r.source,
                "stored": True,
            }
            for r in rows
        ]

    def _to_candles(self, raw_rows: Sequence[dict[str, Any]]) -> list[Candle]:
        out: list[Candle] = []
        for row in raw_rows:
            ts = row.get("timestamp")
            if isinstance(ts, str):
                try:
                    ts = datetime.fromisoformat(ts)
                except ValueError:
                    continue
            if not isinstance(ts, datetime):
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=IST)
            out.append(Candle(
                timestamp=ts.astimezone(timezone.utc),
                open=float(row["open"]), high=float(row["high"]),
                low=float(row["low"]), close=float(row["close"]),
                volume=float(row["volume"]) if row.get("volume") is not None else None,
            ))
        out.sort(key=lambda c: c.timestamp)
        return out

    def _freshness(
        self, quote: dict[str, Any] | None, candles: list[Candle], provider_error: str | None,
        *, stored: bool = False,
    ) -> tuple[str, datetime | None, bool]:
        """Return (status, observed_at, stale) from real timestamps only."""
        now = _now()
        if quote and quote.get("observed_at"):
            try:
                q_at = datetime.fromisoformat(str(quote["observed_at"]))
                age = (now - q_at).total_seconds()
                if age <= LIVE_QUOTE_MAX_AGE_SECONDS:
                    return "live", q_at, False
                if age <= DELAYED_QUOTE_MAX_AGE_SECONDS:
                    return "delayed", q_at, False
                return "stale", q_at, True
            except ValueError:
                pass
        if candles:
            last = candles[-1].timestamp
            age = (now - last).total_seconds()
            if age <= STALE_BAR_MAX_AGE_SECONDS:
                return ("cached" if (stored or quote is None) else "live"), last, False
            return "stale", last, True
        if provider_error:
            return "unavailable", None, True
        return "unavailable", None, True

    async def build_snapshot(
        self,
        instrument: Instrument,
        timeframe: str = "5m",
        *,
        quote: dict[str, Any] | None = None,
        quote_error: str | None = None,
    ) -> dict[str, Any]:
        """Build a single instrument's research snapshot with full provenance."""
        exchange = self._exchange_for(instrument)
        raw_candles, candle_error = await self.fetch_candles(instrument, exchange, timeframe)
        candles = self._to_candles(raw_candles)
        stored = any(bool(r.get("stored")) for r in raw_candles)
        if quote is None and quote_error is None:
            quotes, quote_error = await self.fetch_quotes([instrument])
            quote = quotes.get(instrument.id)
        status, observed_at, stale = self._freshness(
            quote, candles, candle_error or quote_error, stored=stored
        )
        series = compute_indicators(candles) if candles else {}
        snapshot = latest_snapshot(candles, series) if candles else {"bars": 0}
        values: dict[str, Any] = dict(snapshot)

        if quote and quote.get("ltp") is not None:
            values["ltp"] = quote["ltp"]
            values["day_high"] = quote.get("high") or values.get("day_high")
            values["day_low"] = quote.get("low") or values.get("day_low")
            values["volume"] = quote.get("volume") if quote.get("volume") is not None else values.get("volume")
            prev_close = quote.get("prev_close")
            values["gap_pct"] = (
                ((quote["open"] / prev_close) - 1.0) * 100.0
                if quote.get("open") and prev_close and prev_close > 0 else None
            )
        else:
            values["ltp"] = values.get("last_close")
            values["gap_pct"] = None

        if values.get("ltp") is not None and values.get("vwap") is not None and values["vwap"]:
            values["distance_from_vwap_pct"] = ((values["ltp"] / values["vwap"]) - 1.0) * 100.0
            values["above_vwap"] = 1.0 if values["ltp"] > values["vwap"] else 0.0
        else:
            values["distance_from_vwap_pct"] = None
            values["above_vwap"] = None

        if values.get("atr") is not None and values.get("ltp") and values["ltp"] > 0:
            values["atr_pct"] = (values["atr"] / values["ltp"]) * 100.0
        else:
            values["atr_pct"] = None

        if values.get("ema20") is not None and values.get("ema50") is not None:
            values["ema20_above_ema50"] = 1.0 if values["ema20"] > values["ema50"] else 0.0
        else:
            values["ema20_above_ema50"] = None

        if values.get("prev_day_high") is None and len(candles) >= 2:
            # Previous calendar day's high from stored/candle history.
            last_day = candles[-1].timestamp.date()
            prev_bars = [c for c in candles if c.timestamp.date() < last_day]
            if prev_bars:
                prev_date = max(c.timestamp.date() for c in prev_bars)
                values["prev_day_high"] = max(c.high for c in prev_bars if c.timestamp.date() == prev_date)
                values["prev_day_low"] = min(c.low for c in prev_bars if c.timestamp.date() == prev_date)

        if values.get("ltp") is not None and values.get("prev_day_high") is not None:
            values["breakout_prev_day_high"] = 1.0 if values["ltp"] > values["prev_day_high"] else 0.0
        else:
            values["breakout_prev_day_high"] = None
        if values.get("ltp") is not None and values.get("prev_day_low") is not None:
            values["breakdown_prev_day_low"] = 1.0 if values["ltp"] < values["prev_day_low"] else 0.0
        else:
            values["breakdown_prev_day_low"] = None
        if values.get("opening_high") is not None and values.get("ltp") is not None:
            values["opening_range_breakout"] = 1.0 if values["ltp"] > values["opening_high"] else 0.0
        else:
            values["opening_range_breakout"] = None

        rv = values.get("relative_volume")
        values["volume_spike"] = 1.0 if rv is not None and rv > 2.0 else (0.0 if rv is not None else None)
        ltp, bb_upper, bb_lower = values.get("ltp"), values.get("bb_upper"), values.get("bb_lower")
        values["bollinger_breakout"] = (
            (1.0 if ltp > bb_upper else 0.0) if (ltp is not None and bb_upper is not None)
            else ((1.0 if ltp < bb_lower else 0.0) if (ltp is not None and bb_lower is not None) else None)
        )
        values["support_distance_pct"] = (
            ((ltp - values["prev_day_low"]) / ltp * 100.0)
            if (ltp and values.get("prev_day_low") is not None) else None
        )
        values["resistance_distance_pct"] = (
            ((values["prev_day_high"] - ltp) / ltp * 100.0)
            if (ltp and values.get("prev_day_high") is not None) else None
        )
        values["day_high"] = values.get("day_high") or (
            max((c.high for c in candles if c.timestamp.date() == candles[-1].timestamp.date()), default=None)
            if candles else None
        )
        values["day_low"] = values.get("day_low") or (
            min((c.low for c in candles if c.timestamp.date() == candles[-1].timestamp.date()), default=None)
            if candles else None
        )
        if values.get("day_high") and values.get("day_low") and values.get("ltp"):
            span = values["day_high"] - values["day_low"]
            values["distance_from_day_high_pct"] = ((values["day_high"] - values["ltp"]) / values["day_high"]) * 100.0
            values["distance_from_day_low_pct"] = ((values["ltp"] - values["day_low"]) / values["day_high"]) * 100.0 if values["day_high"] else None
            if span > 0:
                values["range_position_pct"] = ((values["ltp"] - values["day_low"]) / span) * 100.0

        return {
            "instrument_id": instrument.id,
            "ticker": instrument.ticker,
            "name": instrument.name,
            "exchange": exchange.code if exchange else "NSE",
            "timeframe": timeframe,
            "data_status": status,
            "stale": stale,
            "observed_at": observed_at.isoformat() if observed_at else None,
            "provider": (quote.get("source") if quote else "angelone"),
            "quote": quote,
            "values": values,
            "series": {
                key: series.get(key, [])
                for key in ("rsi", "macd", "macd_signal", "ema9", "ema21", "vwap", "relative_volume")
            },
            "candles": [
                {
                    "timestamp": c.timestamp.isoformat(),
                    "open": c.open, "high": c.high, "low": c.low, "close": c.close,
                    "volume": c.volume, "is_closed": True,
                }
                for c in candles
            ],
            "indicators": series,
            "last_closed_candle_at": candles[-1].timestamp.isoformat() if candles else None,
            "error": str(sanitize_log_text(candle_error or quote_error))[:200] if (candle_error or quote_error) else None,
            "incomplete_live_candle": bool(quote and status in {"live", "delayed"}),
        }

    def fundamentals_for(self, instrument_id: str) -> dict[str, Any]:
        from app.models.scalper import InstrumentFundamentals

        row = self.db.scalar(
            select(InstrumentFundamentals).where(InstrumentFundamentals.instrument_id == instrument_id)
        )
        if row is None:
            return {}
        return {
            "source": row.source,
            "source_url": row.source_url,
            "last_updated_at": row.last_updated_at.isoformat() if row.last_updated_at else None,
            **{
                key: getattr(row, key)
                for key in (
                    "market_cap_cr", "profit_growth_5y", "sales_growth_5y",
                    "avg_roe_5y", "avg_opm_5y", "debt_to_equity",
                    "promoter_holding", "fii_holding", "dii_holding", "peg_ratio",
                )
            },
        }

    def aggregate(self, candles: Sequence[dict[str, Any]], timeframe: str) -> list[dict[str, Any]]:
        parsed = self._to_candles(candles)
        minutes = INTERVAL_MINUTES.get(timeframe, 5)
        if minutes <= 1:
            return [
                {"timestamp": c.timestamp.isoformat(), "open": c.open, "high": c.high,
                 "low": c.low, "close": c.close, "volume": c.volume, "is_closed": True}
                for c in parsed
            ]
        agg = aggregate_candles(parsed, minutes)
        return [
            {"timestamp": c.timestamp.isoformat(), "open": c.open, "high": c.high,
             "low": c.low, "close": c.close, "volume": c.volume, "is_closed": True}
            for c in agg
        ]
