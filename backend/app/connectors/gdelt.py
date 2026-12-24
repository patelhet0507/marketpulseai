"""GDELT DOC 2.0 API connector (free, keyless).

Docs: https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/
Rate limits are enforced by GDELT; keep polling modest.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from app.connectors.base import (
    BaseConnector,
    NormalizedDocument,
    ProviderCapabilities,
    clean_text,
    ensure_utc,
    truncate,
    validate_http_url,
)
from app.core.errors import ConnectorError, ConnectorMalformedResponse, ConnectorTimeout

GDELT_ENDPOINT = "https://api.gdeltproject.org/api/v2/doc/doc"


class GDELTConnector(BaseConnector):
    key = "gdelt"
    display_name = "GDELT Global News"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        historical=True,
        notes="Global news metadata, updated continuously but not real-time quotes.",
    )
    default_reliability = "B"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        query = self.config.get(
            "query",
            "(stock OR shares OR earnings OR market) sourcelang:english",
        )
        timespan = self.config.get("timespan", "1h")
        params = {
            "query": query,
            "mode": "artlist",
            "format": "json",
            "maxrecords": str(min(limit, 250)),
            "sort": "datedesc",
            "timespan": timespan,
        }
        self._record_request()
        try:
            async with self.http_client() as client:
                response = await client.get(GDELT_ENDPOINT, params=params)
        except httpx.TimeoutException as exc:
            self._mark_error(f"timeout: {exc}")
            raise ConnectorTimeout("GDELT request timed out") from exc
        except httpx.HTTPError as exc:
            self._mark_error(str(exc))
            raise ConnectorError(f"GDELT network error: {exc}") from exc

        self._raise_for_http(response, "GDELT")
        try:
            payload = response.json()
        except ValueError as exc:
            self._mark_error("malformed JSON")
            raise ConnectorMalformedResponse("GDELT returned malformed JSON") from exc

        articles = payload.get("articles", []) if isinstance(payload, dict) else []
        self.records_received = len(articles)
        docs: list[NormalizedDocument] = []
        for raw in articles:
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
        seen = raw.get("seendate")
        published_at = datetime.now(timezone.utc)
        if seen:
            # Format: 20240101T120000Z
            try:
                published_at = ensure_utc(datetime.strptime(seen, "%Y%m%dT%H%M%SZ"))
            except ValueError:
                published_at = datetime.now(timezone.utc)
        return NormalizedDocument(
            external_id=(raw.get("url") or "")[:255] or None,
            url=validate_http_url(raw.get("url")),
            title=clean_text(raw.get("title")) or "(untitled GDELT article)",
            summary=truncate(
                clean_text(
                    f"GDELT aggregated item from {raw.get('domain') or 'unknown domain'}"
                    f" ({raw.get('sourcecountry') or 'unknown country'}, "
                    f"language {raw.get('language') or 'unknown'})."
                ),
                400,
            ),
            published_at=published_at,
            published_at_original=seen,
            original_timezone="UTC (GDELT normalized)",
            payload={
                "domain": raw.get("domain"),
                "sourcecountry": raw.get("sourcecountry"),
                "language": raw.get("language"),
                "socialimage": raw.get("socialimage"),
                "connector": self.key,
            },
        )
