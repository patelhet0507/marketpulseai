"""Market-data adapter interface and implementations.

The same interface supports historical OHLCV, latest prices, volume and
corporate actions. Providers must state their capabilities honestly:
Yahoo's public chart endpoint is unofficial and delayed, and NSE/BSE price
APIs are restricted. Nothing here fabricates prices - the demo seed marks its
generated series as synthetic in the database and in the UI.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.core.config import get_settings
from app.core.errors import ConnectorError, ConnectorUnavailable


@dataclass
class PricePoint:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    adj_close: float | None = None
    volume: float | None = None


@dataclass
class PriceProviderCapabilities:
    realtime: bool = False
    delayed: bool = True
    historical: bool = True
    corporate_actions: bool = False
    restricted: bool = False
    access_type: str = "public"
    licensing_note: str = "Review provider terms before use."
    rate_limit_per_minute: int | None = None
    rate_limit_note: str = "Published request quota not available in this adapter."
    freshness_note: str = "Freshness is provider-specific; no real-time guarantee."
    supported_exchanges: list[str] = field(default_factory=list)
    supported_asset_types: list[str] = field(default_factory=list)
    notes: str = ""


class PriceProvider(ABC):
    key: str = "base"
    display_name: str = "Base price provider"
    capabilities = PriceProviderCapabilities()

    @abstractmethod
    async def fetch_ohlcv(
        self,
        symbol: str,
        *,
        interval: str = "1d",
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[PricePoint]:
        ...

    async def latest_price(self, symbol: str) -> PricePoint | None:
        points = await self.fetch_ohlcv(symbol, interval="1d")
        return points[-1] if points else None


class YahooFinancePriceProvider(PriceProvider):
    """Unofficial public Yahoo chart endpoint.

    Disabled by default (ENABLE_YAHOO_PRICES=false) because access is
    unofficial, rate-limited and may change. Data is delayed, not real-time.
    """

    key = "yahoo"
    display_name = "Yahoo Finance chart (unofficial, delayed)"
    capabilities = PriceProviderCapabilities(
        realtime=False,
        delayed=True,
        historical=True,
        corporate_actions=True,
        restricted=True,
        access_type="unofficial_public_endpoint",
        licensing_note="Unofficial endpoint; users must review and comply with the provider's current terms.",
        rate_limit_per_minute=None,
        rate_limit_note="Quota is unpublished; use conservative polling and honor throttling responses.",
        freshness_note="Delayed quotes; exact delay varies. Never treat as real-time.",
        supported_exchanges=["NASDAQ", "NYSE", "NSE", "BSE"],
        supported_asset_types=["equity", "index", "etf", "adr", "gdr"],
        notes="Unofficial public endpoint; may be rate-limited or blocked. Symbols require verified provider mappings.",
    )

    def __init__(self) -> None:
        self.settings = get_settings()

    async def fetch_ohlcv(
        self,
        symbol: str,
        *,
        interval: str = "1d",
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[PricePoint]:
        if not self.settings.enable_yahoo_prices:
            raise ConnectorUnavailable(
                "Yahoo price access is disabled. Set ENABLE_YAHOO_PRICES=true to opt in to the unofficial endpoint."
            )
        import httpx

        now = datetime.now(timezone.utc)
        end_ts = int((end or now).timestamp())
        start_ts = int((start or (now - timedelta(days=365))).timestamp())
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        params = {
            "period1": start_ts,
            "period2": end_ts,
            "interval": interval,
            "events": "div,splits",
        }
        try:
            async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "Mozilla/5.0 (compatible; MarketPulseAI/0.1)"}) as client:
                response = await client.get(url, params=params)
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            raise ConnectorError(f"Yahoo Finance price fetch failed: {exc}") from exc

        results = (payload.get("chart") or {}).get("result") or []
        if not results:
            return []
        result = results[0]
        timestamps = result.get("timestamp") or []
        quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
        adj = ((result.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose")
        points: list[PricePoint] = []
        for idx, ts in enumerate(timestamps):
            try:
                close = quote["close"][idx]
                if close is None:
                    continue
                points.append(
                    PricePoint(
                        timestamp=datetime.fromtimestamp(ts, tz=timezone.utc),
                        open=quote["open"][idx] or close,
                        high=quote["high"][idx] or close,
                        low=quote["low"][idx] or close,
                        close=close,
                        adj_close=adj[idx] if adj and idx < len(adj) else None,
                        volume=quote["volume"][idx],
                    )
                )
            except (KeyError, IndexError, TypeError):
                continue
        return points


class RestrictedExchangePriceProvider(PriceProvider):
    """NSE/BSE price adapter placeholder with honest unavailability."""

    key = "india_exchange_prices"
    display_name = "NSE/BSE prices (restricted)"
    capabilities = PriceProviderCapabilities(
        realtime=False,
        delayed=True,
        historical=True,
        restricted=True,
        access_type="licensed_or_authorized_only",
        licensing_note="Requires an authorized exchange data licence or permitted endpoint.",
        rate_limit_per_minute=None,
        rate_limit_note="Quota depends on the licensed endpoint and must be documented by the operator.",
        freshness_note="No feed is configured; no freshness is available.",
        supported_exchanges=["NSE", "BSE"],
        supported_asset_types=["equity", "index", "etf"],
        notes="No credentials or endpoint supplied; adapter reports unavailable and does not bypass protections.",
    )

    async def fetch_ohlcv(self, symbol: str, *, interval: str = "1d", start=None, end=None) -> list[PricePoint]:
        raise ConnectorUnavailable(
            "NSE/BSE price data requires authorized access. Configure an official data endpoint or use a licensed vendor."
        )


class AngelOnePriceProvider(PriceProvider):
    """Angel One SmartAPI (authorized, backend-only credentials).

    Used as primary for NSE/BSE. Real-time quotes are available via
    SmartAPI market APIs/WS (when configured); historical candles via
    getCandleData. This adapter exposes candles through the common
    PriceProvider interface.
    """

    key = "angelone"
    display_name = "Angel One SmartAPI (authorized)"
    capabilities = PriceProviderCapabilities(
        realtime=True,
        delayed=False,
        historical=True,
        corporate_actions=False,
        restricted=False,
        access_type="authorized_api_key",
        licensing_note="Requires Angel One SmartAPI credentials and TOTP; use per SmartAPI terms.",
        rate_limit_per_minute=60,
        rate_limit_note="SmartAPI enforces request limits; use conservative polling and backoff.",
        freshness_note="Live when WS/quote is active; otherwise latest fetched candle/quote is labeled by timestamp.",
        supported_exchanges=["NSE", "BSE"],
        supported_asset_types=["equity", "index", "etf"],
        notes="Primary Indian market provider. Credentials stay backend-only; never log secrets/tokens.",
    )

    def __init__(self) -> None:
        self.settings = get_settings()

    async def fetch_ohlcv(
        self,
        symbol: str,
        *,
        interval: str = "1d",
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[PricePoint]:
        if not self.settings.angelone_enabled:
            raise ConnectorUnavailable("Angel One provider is disabled (ANGELONE_ENABLED=false)")
        from app.services.angelone import AngelOneError, get_angelone_client, normalize_interval

        # symbol format: angelone:{EXCHANGE}:{TOKEN}:{TRADINGSYMBOL}
        parts = (symbol or "").split(":", 3)
        if len(parts) != 4 or parts[0] != "angelone":
            raise ConnectorUnavailable(
                "Angel One symbol mapping missing. Set instrument provider_symbols.angelone_token/symbol or refresh instrument master."
            )
        _, exchange, token, tradingsymbol = parts
        client = get_angelone_client(self.settings)
        now = datetime.now(timezone.utc)
        start_dt = start or (now - timedelta(days=365))
        end_dt = end or now
        try:
            interval_name = normalize_interval(interval)
        except AngelOneError as exc:
            raise ConnectorUnavailable(str(exc)) from exc
        # chunk by supported window
        from app.services.angelone import interval_max_days

        max_days = interval_max_days(interval)
        cursor = start_dt
        rows: list[dict] = []
        while cursor < end_dt:
            chunk_end = min(end_dt, cursor + timedelta(days=max_days))
            try:
                chunk = await client.get_candles(exchange=exchange, symboltoken=token, interval=interval_name, from_dt=cursor, to_dt=chunk_end)
            except Exception as exc:
                raise ConnectorError(f"Angel One candle fetch failed: {exc}") from exc
            rows.extend(chunk)
            cursor = chunk_end + timedelta(minutes=1)
            if cursor < end_dt:
                # conservative pacing
                await __import__("asyncio").sleep(max(0.0, 1.0 / max(0.1, self.settings.angelone_rate_limit_per_second)))
        # dedupe/sort
        seen: set[str] = set()
        points: list[PricePoint] = []
        for row in sorted(rows, key=lambda r: r["timestamp"]):
            ts = row["timestamp"]
            key = ts.isoformat()
            if key in seen:
                continue
            seen.add(key)
            points.append(PricePoint(timestamp=ts, open=row["open"], high=row["high"], low=row["low"], close=row["close"], adj_close=None, volume=row.get("volume")))
        return points

    async def latest_quote(self, *, exchange: str, token: str, tradingsymbol: str) -> dict:
        from app.services.angelone import get_angelone_client

        client = get_angelone_client(self.settings)
        return await client.get_quote(exchange=exchange, symboltoken=token, tradingsymbol=tradingsymbol, mode="FULL")


PRICE_PROVIDERS: dict[str, type[PriceProvider]] = {
    "yahoo": YahooFinancePriceProvider,
    "india_exchange_prices": RestrictedExchangePriceProvider,
    "angelone": AngelOnePriceProvider,
}


def get_price_provider(key: str) -> PriceProvider:
    provider_cls = PRICE_PROVIDERS.get(key)
    if provider_cls is None:
        raise ConnectorUnavailable(f"Unknown price provider: {key}")
    return provider_cls()
