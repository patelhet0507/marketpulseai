"""Connector unit tests using local payloads (no network)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.connectors.base import NormalizedDocument, validate_http_url
from app.connectors.gdelt import GDELTConnector
from app.connectors.india_exchanges import NSEConnector
from app.connectors.rss import RSSConnector
from app.connectors.sec_edgar import SECEdgarConnector
from app.core.config import get_settings
from app.core.errors import ConnectorUnavailable


def _source(key="test", config=None, capabilities=None):
    return SimpleNamespace(
        key=key,
        config=config or {},
        capabilities=capabilities or {},
        reliability_level="B",
        enabled=True,
        website_url=None,
    )


def test_rss_normalize_preserves_timestamps():
    connector = RSSConnector(_source(config={"feed_url": "https://example.com/rss"}), get_settings())
    doc = connector.normalize(
        {
            "title": "  Reliance   beats estimates ",
            "link": "https://example.com/news/1",
            "summary": "<p>Strong <b>results</b></p>",
            "published": "Tue, 03 Dec 2024 10:00:00 GMT",
            "published_parsed": (2024, 12, 3, 10, 0, 0, 1, 338, 0),
            "id": "abc",
        }
    )
    assert isinstance(doc, NormalizedDocument)
    assert doc.title == "Reliance beats estimates"
    assert doc.summary == "Strong results"
    assert doc.published_at == datetime(2024, 12, 3, 10, 0, tzinfo=timezone.utc)
    assert doc.published_at_original == "Tue, 03 Dec 2024 10:00:00 GMT"
    assert connector.validate(doc) == []


def test_rss_rejects_bad_urls():
    connector = RSSConnector(_source(config={"feed_url": "https://example.com/rss"}), get_settings())
    doc = connector.normalize(
        {
            "title": "Some title",
            "link": "javascript:alert(1)",
            "summary": "x",
            "published_parsed": (2024, 1, 1, 0, 0, 0, 0, 1, 0),
        }
    )
    assert doc.url is None


def test_gdelt_normalize():
    connector = GDELTConnector(_source(), get_settings())
    doc = connector.normalize(
        {
            "url": "https://news.example.com/story",
            "title": "Nvidia shares jump",
            "seendate": "20240102T151500Z",
            "domain": "news.example.com",
            "sourcecountry": "United States",
            "language": "English",
        }
    )
    assert doc.published_at == datetime(2024, 1, 2, 15, 15, tzinfo=timezone.utc)
    assert doc.published_at_original == "20240102T151500Z"
    assert "news.example.com" in (doc.summary or "")


def test_sec_normalize():
    connector = SECEdgarConnector(_source(config={"form_type": "8-K"}), get_settings())
    doc = connector.normalize(
        {
            "title": "8-K - APPLE INC (0000320193) (Filer)",
            "link": "https://www.sec.gov/Archives/edgar/data/320193/000032019324000001/0000320193-24-000001-index.htm",
            "summary": "Current report filing",
            "updated_parsed": (2024, 2, 2, 17, 30, 0, 4, 33, 0),
        }
    )
    assert doc.title.startswith("8-K")
    assert doc.published_at.tzinfo is not None
    assert connector.validate(doc) == []


@pytest.mark.asyncio
async def test_india_exchange_requires_authorized_endpoint():
    connector = NSEConnector(_source(config={}), get_settings())
    with pytest.raises(ConnectorUnavailable):
        await connector.fetch_updates(limit=5)


def test_url_validation():
    assert validate_http_url("https://example.com/x") == "https://example.com/x"
    assert validate_http_url("javascript:alert(1)") is None
    assert validate_http_url("https://user:pass@example.com/x") is None
    assert validate_http_url(None) is None


def test_deduplicate_by_content_hash():
    connector = RSSConnector(_source(config={"feed_url": "https://example.com/rss"}), get_settings())
    base = dict(
        title="Same headline",
        url="https://example.com/a",
        published_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
    )
    docs = [NormalizedDocument(**base), NormalizedDocument(**base)]
    assert len(connector.deduplicate(docs)) == 1
