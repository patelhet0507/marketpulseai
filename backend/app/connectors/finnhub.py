"""Finnhub market news connector (requires a free API key)."""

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
from app.core.errors import ConnectorUnavailable

FINNHUB_NEWS = "https://finnhub.io/api/v1/news"


class FinnhubConnector(BaseConnector):
    key = "finnhub"
    display_name = "Finnhub market news"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        historical=False,
        requires_auth=True,
        notes="Free tier is rate-limited and delayed; see docs/DATA_SOURCES_AND_QUOTAS.md.",
    )
    default_reliability = "B"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        api_key = self.settings.finnhub_api_key
        if not api_key:
            raise ConnectorUnavailable("FINNHUB_API_KEY is not configured")
        category = self.config.get("category", "general")
        response = await self._http_get(
            FINNHUB_NEWS,
            params={"category": category, "token": api_key},
            provider="Finnhub",
        )
        payload = self._parse_json(response, "Finnhub")

        items = payload if isinstance(payload, list) else []
        self.records_received = len(items)
        docs: list[NormalizedDocument] = []
        for raw in items[:limit]:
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
        ts = raw.get("datetime") or 0
        published = datetime.fromtimestamp(float(ts), tz=timezone.utc) if ts else datetime.now(timezone.utc)
        return NormalizedDocument(
            external_id=str(raw.get("id")) if raw.get("id") is not None else None,
            url=validate_http_url(raw.get("url")),
            title=clean_text(raw.get("headline")) or "(untitled Finnhub item)",
            summary=truncate(clean_text(raw.get("summary")), 800),
            published_at=published,
            published_at_original=str(ts),
            original_timezone="UTC (unix timestamp)",
            payload={
                "source": raw.get("source"),
                "related": raw.get("related"),
                "category": raw.get("category"),
                "connector": self.key,
            },
        )
