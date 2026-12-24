"""NSE and BSE corporate-announcement adapters.

NSE and BSE serve announcements through official websites whose APIs use
session cookies and anti-bot protections. This adapter deliberately does NOT
bypass those protections. It only works when the user supplies an authorized
endpoint/session (for example an official data licence or their own permitted
access), and otherwise reports itself as unavailable.

Capabilities are announcements-only and delayed - never real-time prices.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from app.connectors.base import (
    BaseConnector,
    NormalizedDocument,
    ProviderCapabilities,
    clean_text,
    ensure_utc,
    truncate,
    validate_http_url,
)



class IndiaExchangeAnnouncementConnector(BaseConnector):
    key = "india_exchange"
    exchange_code = "NSE"
    display_name = "India exchange announcements"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        announcements_only=True,
        restricted=True,
        notes=(
            "Official exchange announcements only; requires authorized access. "
            "No real-time or historical prices are provided by this adapter."
        ),
    )
    default_reliability = "A"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        endpoint = self.require_config(
            "authorized_endpoint",
            (
                f"{self.exchange_code} announcements require an authorized endpoint/session. "
                "The app does not bypass the exchange's anti-bot or login protections."
            ),
        )
        headers: dict[str, str] = {}
        cookie_env = self.config.get("cookie_env")
        if cookie_env:
            cookie = os.environ.get(str(cookie_env))
            if cookie:
                headers["Cookie"] = cookie
        response = await self._http_get(endpoint, headers=headers, provider=self.exchange_code)
        payload = self._parse_json(response, self.exchange_code)

        rows = self._extract_rows(payload)
        self.records_received = len(rows)
        docs: list[NormalizedDocument] = []
        for row in rows[:limit]:
            try:
                doc = self.normalize(row)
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

    @staticmethod
    def _extract_rows(payload: Any) -> list[dict]:
        if isinstance(payload, list):
            return [p for p in payload if isinstance(p, dict)]
        if isinstance(payload, dict):
            for key in ("Table", "data", "announcements", "results"):
                value = payload.get(key)
                if isinstance(value, list):
                    return [p for p in value if isinstance(p, dict)]
        return []

    def normalize(self, raw: dict[str, Any]) -> NormalizedDocument:
        title = (
            raw.get("desc")
            or raw.get("NEWS_SUBJECT")
            or raw.get("subject")
            or raw.get("headline")
            or "(exchange announcement)"
        )
        company = raw.get("sm_name") or raw.get("SLONGNAME") or raw.get("company") or ""
        ticker = raw.get("symbol") or raw.get("SCRIP_CD") or raw.get("ticker") or ""
        date_value = raw.get("an_dt") or raw.get("NEWS_DT") or raw.get("timestamp") or ""
        published = _parse_indian_timestamp(str(date_value))
        url = (
            raw.get("attchmntFile")
            or raw.get("ATTACHMENTNAME")
            or raw.get("url")
            or None
        )
        if url and not str(url).startswith("http"):
            base = self.config.get("attachment_base_url", "https://www.bseindia.com")
            url = f"{str(base).rstrip('/')}/{str(url).lstrip('/')}"
        summary = truncate(
            clean_text(f"{company} ({ticker}): {title}") if company else clean_text(str(title)),
            600,
        )
        return NormalizedDocument(
            external_id=str(raw.get("an_id") or raw.get("NEWSID") or url or title)[:255],
            url=validate_http_url(url),
            title=clean_text(str(title)) or "(untitled announcement)",
            summary=summary,
            published_at=published,
            published_at_original=str(date_value) or None,
            original_timezone="Asia/Kolkata",
            payload={
                "exchange": self.exchange_code,
                "company": company,
                "ticker": ticker,
                "raw_keys": sorted(raw.keys())[:20],
                "connector": self.key,
            },
        )


def _parse_indian_timestamp(value: str) -> datetime:
    """Best-effort parse of exchange timestamps; falls back to now (flagged)."""
    for fmt in (
        "%d-%b-%Y %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
        "%d-%m-%Y %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            naive = datetime.strptime(value.strip(), fmt)
            # Exchange timestamps are IST (UTC+5:30).
            from datetime import timedelta

            return ensure_utc(naive.replace(tzinfo=timezone(timedelta(hours=5, minutes=30))))
        except ValueError:
            continue
    return datetime.now(timezone.utc)


class NSEConnector(IndiaExchangeAnnouncementConnector):
    key = "nse"
    exchange_code = "NSE"
    display_name = "NSE corporate announcements"


class BSEConnector(IndiaExchangeAnnouncementConnector):
    key = "bse"
    exchange_code = "BSE"
    display_name = "BSE corporate announcements"
