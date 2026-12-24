"""Alpha Vantage news-sentiment connector (free API key, strict quotas).

Alpha Vantage's free tier is limited (historically 25 requests/day). The
connector never retries aggressively and documents the quota in
docs/DATA_SOURCES_AND_QUOTAS.md. Its vendor sentiment is stored as provider
metadata, never treated as a calibrated probability.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.connectors.base import (
    BaseConnector,
    NormalizedDocument,
    ProviderCapabilities,
    clean_text,
    truncate,
    validate_http_url,
)
from app.core.errors import ConnectorRateLimited, ConnectorUnavailable

ALPHA_VANTAGE_ENDPOINT = "https://www.alphavantage.co/query"


class AlphaVantageConnector(BaseConnector):
    key = "alpha_vantage"
    display_name = "Alpha Vantage news & sentiment"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        historical=True,
        requires_auth=True,
        notes="Free tier is heavily rate-limited; vendor sentiment is not a calibrated probability.",
    )
    default_reliability = "B"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        api_key = self.settings.alpha_vantage_api_key
        if not api_key:
            raise ConnectorUnavailable("ALPHA_VANTAGE_API_KEY is not configured")
        params = {
            "function": "NEWS_SENTIMENT",
            "limit": str(min(limit, 50)),
            "apikey": api_key,
        }
        if self.config.get("topics"):
            params["topics"] = str(self.config["topics"])
        if self.config.get("tickers"):
            params["tickers"] = str(self.config["tickers"])
        response = await self._http_get(
            ALPHA_VANTAGE_ENDPOINT, params=params, provider="Alpha Vantage"
        )
        payload = self._parse_json(response, "Alpha Vantage")

        if isinstance(payload, dict) and ("Note" in payload or "Information" in payload):
            note = str(payload.get("Note") or payload.get("Information"))[:500]
            self._mark_error(note)
            self.rate_limited = True
            raise ConnectorRateLimited(f"Alpha Vantage quota or access restriction hit: {note}")

        feed = payload.get("feed", []) if isinstance(payload, dict) else []
        self.records_received = len(feed)
        docs: list[NormalizedDocument] = []
        for raw in feed[:limit]:
            try:
                doc = self.normalize(raw)
            except Exception:
                self.records_rejected += 1
                continue
            if since and doc.published_at < since:
                continue
            if self.validate(doc):
                self.records_rejected += 1
                continue
            docs.append(doc)
        self._mark_success()
        return self.deduplicate(docs)

    def normalize(self, raw: dict[str, Any]) -> NormalizedDocument:
        time_str = str(raw.get("time_published") or "")
        published = datetime.now(timezone.utc)
        if time_str:
            try:
                published = datetime.strptime(time_str, "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        return NormalizedDocument(
            external_id=str(raw.get("url") or "")[:255] or None,
            url=validate_http_url(raw.get("url")),
            title=clean_text(raw.get("title")) or "(untitled Alpha Vantage item)",
            summary=truncate(clean_text(raw.get("summary")), 800),
            published_at=published,
            published_at_original=time_str or None,
            original_timezone="UTC (provider normalized)",
            payload={
                "vendor_sentiment": raw.get("overall_sentiment_label"),
                "vendor_sentiment_score": raw.get("overall_sentiment_score"),
                "source": raw.get("source"),
                "tickers": [t.get("ticker") for t in (raw.get("ticker_sentiment") or [])][:10],
                "connector": self.key,
            },
        )
