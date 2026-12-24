"""International exchange-disclosure adapter architecture.

LSE, Deutsche Börse, Euronext, TSE, HKEX, SSE, SZSE, TSX and ASX all publish
disclosures, but each requires its own authorized endpoint, licence or API.
This adapter works only with a user-supplied authorized endpoint. Otherwise it
reports unavailability - it never scrapes around protections.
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



class ExchangeDisclosureConnector(BaseConnector):
    key = "exchange_disclosure"
    display_name = "International exchange disclosures"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        announcements_only=True,
        restricted=True,
        notes="Requires an authorized exchange endpoint; capabilities vary by exchange.",
    )
    default_reliability = "A"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        exchange = self.config.get("exchange_code", "INTL")
        endpoint = self.require_config(
            "authorized_endpoint",
            (
                f"{exchange} disclosures require an authorized endpoint. "
                "Configure one in the source registry if you have access."
            ),
        )
        response = await self._http_get(endpoint, provider=exchange)
        payload = self._parse_json(response, exchange)

        rows = payload if isinstance(payload, list) else payload.get("items", []) if isinstance(payload, dict) else []
        self.records_received = len(rows)
        docs: list[NormalizedDocument] = []
        for row in rows[:limit]:
            if not isinstance(row, dict):
                self.records_rejected += 1
                continue
            try:
                doc = self.normalize({**row, "exchange_code": exchange})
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
        title = raw.get("title") or raw.get("headline") or raw.get("subject") or "(disclosure)"
        company = raw.get("company") or raw.get("issuer") or ""
        date_value = raw.get("published_at") or raw.get("date") or raw.get("timestamp")
        published = datetime.now(timezone.utc)
        original = str(date_value) if date_value else None
        if date_value:
            try:
                published = datetime.fromisoformat(str(date_value).replace("Z", "+00:00"))
                if published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        return NormalizedDocument(
            external_id=str(raw.get("id") or raw.get("url") or title)[:255],
            url=validate_http_url(raw.get("url")),
            title=clean_text(f"{company}: {title}" if company else title) or "(disclosure)",
            summary=truncate(clean_text(raw.get("summary")), 800),
            published_at=published,
            published_at_original=original,
            original_timezone=str(raw.get("timezone") or "UTC"),
            payload={
                "exchange": raw.get("exchange_code"),
                "company": company,
                "ticker": raw.get("ticker"),
                "connector": self.key,
            },
        )


class UnavailableConnector(BaseConnector):
    """Honest placeholder for providers awaiting credentials/authorization."""

    key = "unavailable"
    display_name = "Unavailable provider"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=False,
        historical=False,
        restricted=True,
        requires_auth=True,
        notes="No authorized integration configured.",
    )
    default_reliability = "B"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        from app.core.errors import ConnectorUnavailable

        raise ConnectorUnavailable(
            self.config.get("reason", "This provider has no authorized integration configured.")
        )

    def normalize(self, raw: dict[str, Any]) -> NormalizedDocument:  # pragma: no cover
        raise NotImplementedError("Unavailable connector cannot normalize data")
