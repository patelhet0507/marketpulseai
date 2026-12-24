"""Optional social connectors: X API and Reddit.

Neither is required for the app to function. Without paid/authorized access,
use curated RSS feeds instead (see seeded sources). Content from these
platforms is untrusted (reliability C/D) and carries no assumed credibility.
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
from app.core.errors import ConnectorError, ConnectorUnavailable

import httpx

X_RECENT_SEARCH = "https://api.x.com/2/tweets/search/recent"
REDDIT_TOKEN = "https://www.reddit.com/api/v1/access_token"
REDDIT_API = "https://oauth.reddit.com"


class XConnector(BaseConnector):
    key = "x_api"
    display_name = "X (Twitter) recent search"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        requires_auth=True,
        notes="Requires X API access. Reliability C/D: verify before use.",
    )
    default_reliability = "C"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        token = self.settings.x_bearer_token
        if not token:
            raise ConnectorUnavailable("X_BEARER_TOKEN is not configured")
        query = self.config.get("query", "(stocks OR earnings) -is:retweet lang:en")
        params = {
            "query": query,
            "max_results": str(min(max(limit, 10), 100)),
            "tweet.fields": "created_at,author_id,public_metrics,lang",
        }
        response = await self._http_get(
            X_RECENT_SEARCH,
            params=params,
            headers={"Authorization": f"Bearer {token}"},
            provider="X API",
        )
        payload = self._parse_json(response, "X API")
        posts = payload.get("data", []) if isinstance(payload, dict) else []
        self.records_received = len(posts)
        docs = []
        for raw in posts[:limit]:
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
        created = raw.get("created_at")
        published = datetime.now(timezone.utc)
        if created:
            try:
                published = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
            except ValueError:
                pass
        text = clean_text(raw.get("text")) or "(empty post)"
        tweet_id = str(raw.get("id", ""))
        return NormalizedDocument(
            external_id=tweet_id[:255] or None,
            url=f"https://x.com/i/web/status/{tweet_id}" if tweet_id else None,
            title=truncate(text, 140) or "(post)",
            summary=truncate(text, 600),
            published_at=published,
            published_at_original=created,
            original_timezone="UTC",
            payload={
                "author_id": raw.get("author_id"),
                "public_metrics": raw.get("public_metrics"),
                "connector": self.key,
                "untrusted": True,
            },
        )


class RedditConnector(BaseConnector):
    key = "reddit"
    display_name = "Reddit subreddit stream"
    capabilities = ProviderCapabilities(
        realtime=False,
        delayed=True,
        requires_auth=True,
        notes="Requires Reddit OAuth app credentials. Reliability D unless curated.",
    )
    default_reliability = "D"

    async def fetch_updates(self, since: datetime | None = None, limit: int = 50) -> list[NormalizedDocument]:
        client_id = self.settings.reddit_client_id
        client_secret = self.settings.reddit_client_secret
        if not (client_id and client_secret):
            raise ConnectorUnavailable("Reddit client credentials are not configured")
        subreddit = self.config.get("subreddit", "stocks")
        self._record_request()
        try:
            async with self.http_client() as client:
                token_resp = await client.post(
                    REDDIT_TOKEN,
                    data={"grant_type": "client_credentials"},
                    auth=(client_id, client_secret),
                    headers={"User-Agent": self.settings.reddit_user_agent},
                )
                self._mark_http(token_resp.status_code)
                self._raise_for_http(token_resp, "Reddit OAuth")
                token = token_resp.json().get("access_token")
        except httpx.HTTPError as exc:
            self._mark_error(str(exc))
            raise ConnectorError(f"Reddit OAuth network error: {exc}") from exc

        listing = await self._http_get(
            f"{REDDIT_API}/r/{subreddit}/new.json",
            params={"limit": min(limit, 100)},
            headers={
                "Authorization": f"bearer {token}",
                "User-Agent": self.settings.reddit_user_agent,
            },
            provider="Reddit",
        )
        payload = self._parse_json(listing, "Reddit")
        children = ((payload.get("data") or {}).get("children") or []) if isinstance(payload, dict) else []
        self.records_received = len(children)
        docs = []
        for child in children[:limit]:
            raw = child.get("data") or {}
            try:
                doc = self.normalize({**raw, "subreddit": subreddit})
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
        created = raw.get("created_utc")
        published = (
            datetime.fromtimestamp(float(created), tz=timezone.utc)
            if created
            else datetime.now(timezone.utc)
        )
        title = clean_text(raw.get("title")) or "(reddit post)"
        body = truncate(clean_text(raw.get("selftext")), 600)
        permalink = raw.get("permalink")
        return NormalizedDocument(
            external_id=str(raw.get("id"))[:255] if raw.get("id") else None,
            url=validate_http_url(f"https://www.reddit.com{permalink}" if permalink else raw.get("url")),
            title=title,
            summary=body,
            published_at=published,
            published_at_original=str(created),
            original_timezone="UTC",
            payload={
                "subreddit": raw.get("subreddit"),
                "score": raw.get("score"),
                "num_comments": raw.get("num_comments"),
                "connector": self.key,
                "untrusted": True,
            },
        )
