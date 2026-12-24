"""Provider-adapter contract shared by every data connector.

Rules encoded here:
- External content is untrusted data. Connectors only extract metadata,
  links and permitted short summaries; they never execute article content.
- Every timestamp is normalized to UTC while the original string and
  timezone are preserved.
- Failures are surfaced as ConnectorError/ConnectorUnavailable, never as
  invented data.
"""

from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, ClassVar
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.core.errors import ConnectorUnavailable


# ---------------------------------------------------------------------------
# Value objects
# ---------------------------------------------------------------------------


@dataclass
class ProviderCapabilities:
    realtime: bool = False
    delayed: bool = False
    historical: bool = False
    announcements_only: bool = False
    restricted: bool = False
    requires_auth: bool = False
    full_text_allowed: bool = False
    notes: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "realtime": self.realtime,
            "delayed": self.delayed,
            "historical": self.historical,
            "announcements_only": self.announcements_only,
            "restricted": self.restricted,
            "requires_auth": self.requires_auth,
            "full_text_allowed": self.full_text_allowed,
            "notes": self.notes,
        }


@dataclass
class RateLimitStatus:
    limit: int | None = None
    remaining: int | None = None
    window_seconds: int = 60
    reset_at: datetime | None = None
    note: str = "unknown"

    def as_dict(self) -> dict[str, Any]:
        return {
            "limit": self.limit,
            "remaining": self.remaining,
            "window_seconds": self.window_seconds,
            "reset_at": self.reset_at.isoformat() if self.reset_at else None,
            "note": self.note,
        }


@dataclass
class ConnectorHealth:
    status: str  # healthy | degraded | failing | disabled | unconfigured
    detail: str = ""
    last_error: str | None = None
    last_success_at: datetime | None = None
    requests_last_minute: int = 0
    rate_limit: RateLimitStatus = field(default_factory=RateLimitStatus)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "detail": self.detail,
            "last_error": self.last_error,
            "last_success_at": self.last_success_at.isoformat() if self.last_success_at else None,
            "requests_last_minute": self.requests_last_minute,
            "rate_limit": self.rate_limit.as_dict(),
        }


class NormalizedDocument(BaseModel):
    """Provider-neutral document ready for the event pipeline."""

    external_id: str | None = None
    url: str | None = None
    title: str
    summary: str | None = None
    published_at: datetime
    published_at_original: str | None = None
    original_timezone: str = "UTC"
    language: str = "en"
    payload: dict[str, Any] = Field(default_factory=dict)
    is_synthetic: bool = False

    @property
    def content_hash(self) -> str:
        basis = "|".join(
            [
                normalize_text(self.title),
                (self.url or "").strip().lower(),
                self.published_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M"),
            ]
        )
        return hashlib.sha256(basis.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_WHITESPACE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    return _WHITESPACE.sub(" ", (text or "").strip().lower())


def clean_text(text: str | None) -> str | None:
    if not text:
        return None
    # Strip tags crudely - summaries are metadata, not rendered HTML.
    no_tags = re.sub(r"<[^>]+>", " ", text)
    cleaned = _WHITESPACE.sub(" ", no_tags).strip()
    return cleaned or None


def truncate(text: str | None, max_chars: int = 800) -> str | None:
    if not text:
        return None
    return text[:max_chars].rsplit(" ", 1)[0] + "…" if len(text) > max_chars else text


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def validate_http_url(url: str | None) -> str | None:
    if not url:
        return None
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    if parsed.username or parsed.password:
        return None  # never accept embedded credentials
    return url.strip()


# ---------------------------------------------------------------------------
# Base adapter
# ---------------------------------------------------------------------------


class BaseConnector(ABC):
    """Common interface every provider adapter implements."""

    key: ClassVar[str] = "base"
    display_name: ClassVar[str] = "Base connector"
    capabilities: ProviderCapabilities = ProviderCapabilities()
    default_reliability: ClassVar[str] = "B"

    def __init__(self, source: Any, settings: Settings):
        # ``source`` is a Source ORM row or a lightweight stand-in in tests.
        self.source = source
        self.settings = settings
        self.config: dict[str, Any] = dict(getattr(source, "config", None) or {})
        self._last_error: str | None = None
        self._last_success: datetime | None = None
        self._request_times: list[datetime] = []
        # Reliability metadata exposed to the ingestion service.
        self.last_http_status: int | None = None
        self.rate_limited: bool = False
        self.records_received: int = 0
        self.records_rejected: int = 0
        self.provider_note: str = ""

    # -- required interface --------------------------------------------------

    @abstractmethod
    async def fetch_updates(
        self, since: datetime | None = None, limit: int = 50
    ) -> list[NormalizedDocument]:
        """Fetch, normalize and return new documents."""

    @abstractmethod
    def normalize(self, raw: dict[str, Any]) -> NormalizedDocument:
        """Convert one provider payload into a NormalizedDocument."""

    def validate(self, doc: NormalizedDocument) -> list[str]:
        errors: list[str] = []
        if not doc.title or len(doc.title.strip()) < 3:
            errors.append("title too short")
        if doc.published_at is None:
            errors.append("missing publication timestamp")
        elif doc.published_at.tzinfo is None:
            errors.append("publication timestamp is not timezone-aware")
        if doc.url and validate_http_url(doc.url) is None:
            errors.append("invalid source URL")
        return errors

    def deduplicate(self, docs: list[NormalizedDocument]) -> list[NormalizedDocument]:
        seen: set[str] = set()
        unique: list[NormalizedDocument] = []
        for doc in docs:
            digest = doc.content_hash
            if digest in seen:
                continue
            seen.add(digest)
            unique.append(doc)
        return unique

    async def get_health(self) -> ConnectorHealth:
        minute_ago = datetime.now(timezone.utc).timestamp() - 60
        recent = [t for t in self._request_times if t.timestamp() >= minute_ago]
        if self._last_error:
            status = "failing"
        elif self._last_success:
            status = "healthy"
        else:
            status = "degraded"
        return ConnectorHealth(
            status=status,
            detail=self.capabilities.notes,
            last_error=self._last_error,
            last_success_at=self._last_success,
            requests_last_minute=len(recent),
            rate_limit=self.get_rate_limit_status(),
        )

    def get_rate_limit_status(self) -> RateLimitStatus:
        limit = self.config.get("rate_limit_per_minute")
        minute_ago = datetime.now(timezone.utc).timestamp() - 60
        used = len([t for t in self._request_times if t.timestamp() >= minute_ago])
        return RateLimitStatus(
            limit=limit,
            remaining=(max(limit - used, 0) if limit else None),
            note=self.config.get("rate_limit_note", "provider limits apply"),
        )

    # -- shared plumbing ------------------------------------------------------

    def _mark_http(self, status: int | None) -> None:
        if status is not None:
            self.last_http_status = int(status)

    def _raise_for_http(self, response: Any, provider: str) -> None:
        """Map an HTTP response to a typed connector failure."""
        status = getattr(response, "status_code", None)
        self._mark_http(status)
        if status is not None and status == 429:
            self.rate_limited = True
            retry_after = None
            try:
                retry_after = int(response.headers.get("retry-after"))
            except (TypeError, ValueError, AttributeError):
                pass
            from app.core.errors import ConnectorRateLimited

            raise ConnectorRateLimited(
                f"{provider} rate limit reached (HTTP 429)",
                retry_after=retry_after,
                detail={"source": getattr(self.source, "key", None)},
            )
        if status is not None and status >= 400:
            from app.core.errors import ConnectorError

            raise ConnectorError(f"{provider} returned HTTP {status}")

    async def _http_get(
        self,
        url: str,
        *,
        params: dict | None = None,
        headers: dict | None = None,
        provider: str = "provider",
    ) -> httpx.Response:
        """Perform one polite HTTP GET with typed failure mapping."""
        from app.core.errors import ConnectorError, ConnectorTimeout

        self._record_request()
        try:
            async with self.http_client() as client:
                response = await client.get(url, params=params, headers=headers)
        except httpx.TimeoutException as exc:
            self._mark_error(f"timeout: {exc}")
            raise ConnectorTimeout(f"{provider} request timed out") from exc
        except httpx.HTTPError as exc:
            self._mark_error(str(exc))
            raise ConnectorError(f"{provider} network error: {exc}") from exc
        self._raise_for_http(response, provider)
        return response

    def _parse_json(self, response: httpx.Response, provider: str = "provider"):
        from app.core.errors import ConnectorMalformedResponse

        try:
            return response.json()
        except ValueError as exc:
            self._mark_error("malformed JSON")
            raise ConnectorMalformedResponse(f"{provider} returned malformed JSON") from exc

    def _record_request(self) -> None:
        self._request_times.append(datetime.now(timezone.utc))
        # Keep memory bounded.
        if len(self._request_times) > 500:
            self._request_times = self._request_times[-200:]

    def _mark_success(self) -> None:
        self._last_error = None
        self._last_success = datetime.now(timezone.utc)

    def _mark_error(self, message: str) -> None:
        self._last_error = message[:1000]

    def http_headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.settings.sec_user_agent
            if "sec.gov" in str(self.config.get("base_url", ""))
            else "MarketPulseAI/0.1 (+personal research; contact in README)",
            "Accept": "application/json, application/rss+xml, application/atom+xml, text/xml;q=0.9, */*;q=0.8",
        }

    def http_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.settings.http_timeout_seconds,
            headers=self.http_headers(),
            follow_redirects=True,
        )

    def require_config(self, key: str, reason: str | None = None) -> str:
        value = self.config.get(key)
        if not value:
            raise ConnectorUnavailable(
                reason or f"{self.display_name} requires configuration: {key}",
                detail={"source": getattr(self.source, "key", None), "missing": key},
            )
        return str(value)
