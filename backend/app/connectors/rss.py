"""Generic RSS/Atom connector.

Used by financial news sources, regulator press feeds and curated social
alternatives. Only headline, link, timestamps and the feed-provided summary
are stored; full article text is never fetched or persisted.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import feedparser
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


class RSSConnector(BaseConnector):
    key = "rss"
    display_name = "RSS / Atom feed"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        historical=False,
        announcements_only=False,
        notes="Delayed to the feed's own publication cadence. Summaries only.",
    )
    default_reliability = "B"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        feed_url = self.require_config("feed_url", "RSS source has no feed_url configured")
        self._record_request()
        try:
            async with self.http_client() as client:
                response = await client.get(feed_url)
        except httpx.TimeoutException as exc:
            self._mark_error(f"timeout: {exc}")
            raise ConnectorTimeout(f"RSS request timed out for {feed_url}") from exc
        except httpx.HTTPError as exc:
            self._mark_error(str(exc))
            raise ConnectorError(f"RSS fetch failed for {feed_url}: {exc}") from exc

        self._raise_for_http(response, "RSS")
        parsed = feedparser.parse(response.content)
        if parsed.bozo and not parsed.entries:
            self._mark_error(f"Malformed feed: {parsed.bozo_exception}")
            raise ConnectorMalformedResponse(f"Could not parse feed {feed_url}: {parsed.bozo_exception}")

        self.records_received = len(parsed.entries)
        docs: list[NormalizedDocument] = []
        for entry in parsed.entries[: max(limit * 2, limit)]:
            raw = {
                "title": entry.get("title"),
                "link": entry.get("link"),
                "summary": entry.get("summary") or entry.get("description"),
                "published": entry.get("published") or entry.get("updated"),
                "published_parsed": entry.get("published_parsed") or entry.get("updated_parsed"),
                "id": entry.get("id") or entry.get("link"),
                "author": entry.get("author"),
            }
            try:
                doc = self.normalize(raw)
            except Exception:
                continue
            if since and doc.published_at < since:
                continue
            validation_errors = self.validate(doc)
            if validation_errors:
                self.records_rejected += 1
                continue
            docs.append(doc)
            if len(docs) >= limit:
                break

        self._mark_success()
        return self.deduplicate(docs)

    def normalize(self, raw: dict[str, Any]) -> NormalizedDocument:
        published_original = raw.get("published")
        published_at: datetime
        if raw.get("published_parsed"):
            struct = raw["published_parsed"]
            published_at = datetime(*struct[:6], tzinfo=timezone.utc)
        elif published_original:
            from email.utils import parsedate_to_datetime

            published_at = ensure_utc(parsedate_to_datetime(published_original))
        else:
            # No timestamp in the feed: first-seen time is the only honest
            # fallback, and the pipeline records that fact.
            published_at = datetime.now(timezone.utc)
            published_original = None

        summary = truncate(clean_text(raw.get("summary")), 800)
        return NormalizedDocument(
            external_id=str(raw.get("id"))[:255] if raw.get("id") else None,
            url=validate_http_url(raw.get("link")),
            title=clean_text(raw.get("title")) or "(untitled feed entry)",
            summary=summary,
            published_at=published_at,
            published_at_original=published_original,
            original_timezone="UTC (feed-normalized)",
            payload={"feed_author": raw.get("author"), "connector": self.key},
        )
