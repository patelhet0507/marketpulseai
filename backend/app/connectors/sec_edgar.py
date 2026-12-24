"""SEC EDGAR connector using the official current-filings Atom feed.

No API key is needed for public filings, but SEC requires a descriptive
User-Agent with a real contact address and fair-access rate limits
(https://www.sec.gov/os/webmaster-faq#code-support).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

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
from app.core.errors import (
    ConnectorError,
    ConnectorMalformedResponse,
    ConnectorNotConfigured,
    ConnectorTimeout,
)
from app.services.provider_config import validate_sec_user_agent

SEC_FILINGS_ATOM = (
    "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&CIK=&type={form_type}"
    "&company=&dateb=&owner=include&count={count}&output=atom"
)


class SECEdgarConnector(BaseConnector):
    key = "sec_edgar"
    display_name = "SEC EDGAR filings"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        historical=True,
        announcements_only=True,
        notes="Official company disclosures (8-K and configured forms). Not a price feed.",
    )
    default_reliability = "A"

    def _check_user_agent(self) -> None:
        ok, reason = validate_sec_user_agent(self.settings.sec_user_agent)
        if not ok:
            raise ConnectorNotConfigured(
                reason, detail={"source": getattr(self.source, "key", None), "env": "SEC_USER_AGENT"}
            )

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        self._check_user_agent()
        form_type = quote_plus(str(self.config.get("form_type", "8-K")))
        url = SEC_FILINGS_ATOM.format(form_type=form_type, count=min(max(limit, 10), 100))
        self._record_request()
        try:
            async with self.http_client() as client:
                response = await client.get(url)
        except httpx.TimeoutException as exc:
            self._mark_error(f"timeout: {exc}")
            raise ConnectorTimeout("SEC EDGAR request timed out") from exc
        except httpx.HTTPError as exc:
            self._mark_error(str(exc))
            raise ConnectorError(f"SEC EDGAR network error: {exc}") from exc

        self._raise_for_http(response, "SEC EDGAR")
        parsed = feedparser.parse(response.content)
        if parsed.bozo and not parsed.entries:
            self._mark_error(f"SEC feed parse failure: {parsed.bozo_exception}")
            raise ConnectorMalformedResponse("Could not parse SEC EDGAR feed")

        self.records_received = len(parsed.entries)
        docs: list[NormalizedDocument] = []
        for entry in parsed.entries[:limit]:
            raw = {
                "title": entry.get("title"),
                "link": entry.get("link"),
                "summary": entry.get("summary"),
                "updated": entry.get("updated"),
                "updated_parsed": entry.get("updated_parsed"),
                "id": entry.get("id") or entry.get("link"),
            }
            try:
                doc = self.normalize(raw)
            except Exception:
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
        updated = raw.get("updated_parsed")
        if updated:
            published = datetime(*updated[:6], tzinfo=timezone.utc)
        else:
            published = datetime.now(timezone.utc)
        title = clean_text(raw.get("title")) or "(untitled SEC filing)"
        # Feed titles look like: "8-K - APPLE INC (0000320193) (Filer)"
        summary = truncate(
            clean_text(raw.get("summary")) or f"SEC EDGAR filing notice: {title}",
            600,
        )
        return NormalizedDocument(
            external_id=str(raw.get("id"))[:255] if raw.get("id") else None,
            url=validate_http_url(raw.get("link")),
            title=title,
            summary=summary,
            published_at=ensure_utc(published),
            published_at_original=raw.get("updated"),
            original_timezone="America/New_York (EDGAR), normalized to UTC",
            payload={"form_type": self.config.get("form_type", "8-K"), "connector": self.key},
        )
