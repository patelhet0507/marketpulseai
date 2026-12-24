"""Development seed data: exchanges, a starter instrument universe, sources.

Everything here is reference configuration (real tickers, real exchange names,
real public feed URLs). Demo mode additionally creates clearly-labelled
synthetic events, prices and predictions - never mixed silently with real data.
"""

from __future__ import annotations

import hashlib
import random
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import utcnow
from app.models.ai import ModelRegistry, Prediction
from app.models.events import EventEntity, NewsEvent, RawDocument
from app.models.market import Exchange, Instrument, PriceBar
from app.models.sources import Source
from app.models.user import UserSettings, Watchlist, WatchlistItem
from app.services.predictions import PredictionService

DEMO_WARNING = "SYNTHETIC DEMO DATA - not real market information."

EXCHANGES: list[dict[str, Any]] = [
    {"code": "NSE", "name": "National Stock Exchange of India", "country": "IN", "timezone": "Asia/Kolkata", "mic": "XNSE", "currency": "INR",
     "capabilities": {"disclosures": "restricted", "prices": "restricted", "notes": "Official data requires authorized access."}},
    {"code": "BSE", "name": "BSE Ltd", "country": "IN", "timezone": "Asia/Kolkata", "mic": "XBOM", "currency": "INR",
     "capabilities": {"disclosures": "restricted", "prices": "restricted", "notes": "Official data requires authorized access."}},
    {"code": "NASDAQ", "name": "Nasdaq Stock Market", "country": "US", "timezone": "America/New_York", "mic": "XNAS", "currency": "USD",
     "capabilities": {"disclosures": "available_via_sec", "prices": "delayed_optional", "notes": "SEC EDGAR filings; prices via optional delayed provider."}},
    {"code": "NYSE", "name": "New York Stock Exchange", "country": "US", "timezone": "America/New_York", "mic": "XNYS", "currency": "USD",
     "capabilities": {"disclosures": "available_via_sec", "prices": "delayed_optional", "notes": "SEC EDGAR filings; prices via optional delayed provider."}},
    {"code": "LSE", "name": "London Stock Exchange", "country": "GB", "timezone": "Europe/London", "mic": "XLON", "currency": "GBP",
     "capabilities": {"disclosures": "restricted", "prices": "unavailable", "notes": "Adapter architecture only; authorized endpoint required."}},
    {"code": "XETRA", "name": "Deutsche Börse XETRA", "country": "DE", "timezone": "Europe/Berlin", "mic": "XETR", "currency": "EUR",
     "capabilities": {"disclosures": "restricted", "prices": "unavailable", "notes": "Adapter architecture only."}},
    {"code": "EPA", "name": "Euronext Paris", "country": "FR", "timezone": "Europe/Paris", "mic": "XPAR", "currency": "EUR",
     "capabilities": {"disclosures": "restricted", "prices": "unavailable", "notes": "Adapter architecture only."}},
    {"code": "TSE", "name": "Tokyo Stock Exchange", "country": "JP", "timezone": "Asia/Tokyo", "mic": "XTKS", "currency": "JPY",
     "capabilities": {"disclosures": "restricted", "prices": "unavailable", "notes": "Adapter architecture only."}},
    {"code": "HKEX", "name": "Hong Kong Exchanges and Clearing", "country": "HK", "timezone": "Asia/Hong_Kong", "mic": "XHKG", "currency": "HKD",
     "capabilities": {"disclosures": "restricted", "prices": "unavailable", "notes": "Adapter architecture only."}},
    {"code": "SSE", "name": "Shanghai Stock Exchange", "country": "CN", "timezone": "Asia/Shanghai", "mic": "XSHG", "currency": "CNY",
     "capabilities": {"disclosures": "restricted", "prices": "unavailable", "notes": "Adapter architecture only."}},
    {"code": "SZSE", "name": "Shenzhen Stock Exchange", "country": "CN", "timezone": "Asia/Shanghai", "mic": "XSHE", "currency": "CNY",
     "capabilities": {"disclosures": "restricted", "prices": "unavailable", "notes": "Adapter architecture only."}},
    {"code": "TSX", "name": "Toronto Stock Exchange", "country": "CA", "timezone": "America/Toronto", "mic": "XTSE", "currency": "CAD",
     "capabilities": {"disclosures": "restricted", "prices": "unavailable", "notes": "Adapter architecture only."}},
    {"code": "ASX", "name": "Australian Securities Exchange", "country": "AU", "timezone": "Australia/Sydney", "mic": "XASX", "currency": "AUD",
     "capabilities": {"disclosures": "restricted", "prices": "unavailable", "notes": "Adapter architecture only."}},
]

INSTRUMENTS: list[dict[str, Any]] = [
    # India - NSE primary listings
    {"exchange": "NSE", "ticker": "RELIANCE", "name": "Reliance Industries Ltd", "sector": "Energy", "industry": "Oil & Gas", "country": "IN", "currency": "INR", "aliases": ["Reliance", "RIL"]},
    {"exchange": "NSE", "ticker": "TCS", "name": "Tata Consultancy Services Ltd", "sector": "Technology", "industry": "IT Services", "country": "IN", "currency": "INR", "aliases": ["Tata Consultancy"]},
    {"exchange": "NSE", "ticker": "HDFCBANK", "name": "HDFC Bank Ltd", "sector": "Financials", "industry": "Banking", "country": "IN", "currency": "INR", "aliases": ["HDFC Bank"]},
    {"exchange": "NSE", "ticker": "INFY", "name": "Infosys Ltd", "sector": "Technology", "industry": "IT Services", "country": "IN", "currency": "INR", "aliases": []},
    {"exchange": "NSE", "ticker": "ICICIBANK", "name": "ICICI Bank Ltd", "sector": "Financials", "industry": "Banking", "country": "IN", "currency": "INR", "aliases": ["ICICI Bank"]},
    {"exchange": "NSE", "ticker": "SBIN", "name": "State Bank of India", "sector": "Financials", "industry": "Banking", "country": "IN", "currency": "INR", "aliases": ["SBI", "State Bank"]},
    {"exchange": "NSE", "ticker": "BHARTIARTL", "name": "Bharti Airtel Ltd", "sector": "Communication Services", "industry": "Telecom", "country": "IN", "currency": "INR", "aliases": ["Airtel", "Bharti"]},
    {"exchange": "NSE", "ticker": "ITC", "name": "ITC Ltd", "sector": "Consumer Staples", "industry": "FMCG", "country": "IN", "currency": "INR", "aliases": []},
    {"exchange": "NSE", "ticker": "LT", "name": "Larsen & Toubro Ltd", "sector": "Industrials", "industry": "Engineering", "country": "IN", "currency": "INR", "aliases": ["L&T", "Larsen and Toubro"]},
    {"exchange": "NSE", "ticker": "TATAMOTORS", "name": "Tata Motors Ltd", "sector": "Consumer Discretionary", "industry": "Automobiles", "country": "IN", "currency": "INR", "aliases": ["Tata Motors"]},
    {"exchange": "NSE", "ticker": "SUNPHARMA", "name": "Sun Pharmaceutical Industries Ltd", "sector": "Healthcare", "industry": "Pharmaceuticals", "country": "IN", "currency": "INR", "aliases": ["Sun Pharma"]},
    # US
    {"exchange": "NASDAQ", "ticker": "AAPL", "name": "Apple Inc.", "sector": "Technology", "industry": "Consumer Electronics", "country": "US", "currency": "USD", "aliases": ["Apple"]},
    {"exchange": "NASDAQ", "ticker": "MSFT", "name": "Microsoft Corp", "sector": "Technology", "industry": "Software", "country": "US", "currency": "USD", "aliases": ["Microsoft"]},
    {"exchange": "NASDAQ", "ticker": "NVDA", "name": "NVIDIA Corp", "sector": "Technology", "industry": "Semiconductors", "country": "US", "currency": "USD", "aliases": ["Nvidia"]},
    {"exchange": "NASDAQ", "ticker": "TSLA", "name": "Tesla Inc.", "sector": "Consumer Discretionary", "industry": "Automobiles", "country": "US", "currency": "USD", "aliases": ["Tesla"]},
    {"exchange": "NASDAQ", "ticker": "AMZN", "name": "Amazon.com Inc.", "sector": "Consumer Discretionary", "industry": "E-commerce", "country": "US", "currency": "USD", "aliases": ["Amazon"]},
    {"exchange": "NASDAQ", "ticker": "GOOGL", "name": "Alphabet Inc. Class A", "sector": "Communication Services", "industry": "Internet", "country": "US", "currency": "USD", "aliases": ["Google", "Alphabet"]},
    {"exchange": "NASDAQ", "ticker": "META", "name": "Meta Platforms Inc.", "sector": "Communication Services", "industry": "Internet", "country": "US", "currency": "USD", "aliases": ["Facebook", "Meta"]},
    {"exchange": "NASDAQ", "ticker": "MRNA", "name": "Moderna Inc.", "sector": "Healthcare", "industry": "Biotechnology", "country": "US", "currency": "USD", "aliases": ["Moderna"]},
    {"exchange": "NYSE", "ticker": "JPM", "name": "JPMorgan Chase & Co.", "sector": "Financials", "industry": "Banking", "country": "US", "currency": "USD", "aliases": ["JPMorgan", "JP Morgan"]},
    {"exchange": "NYSE", "ticker": "XOM", "name": "Exxon Mobil Corp", "sector": "Energy", "industry": "Oil & Gas", "country": "US", "currency": "USD", "aliases": ["Exxon"]},
    {"exchange": "NYSE", "ticker": "JNJ", "name": "Johnson & Johnson", "sector": "Healthcare", "industry": "Pharmaceuticals", "country": "US", "currency": "USD", "aliases": ["J&J"]},
    {"exchange": "NYSE", "ticker": "PFE", "name": "Pfizer Inc.", "sector": "Healthcare", "industry": "Pharmaceuticals", "country": "US", "currency": "USD", "aliases": []},
    # Benchmarks / indices (price series optional)
    {"exchange": "NYSE", "ticker": "SPY", "name": "SPDR S&P 500 ETF Trust", "sector": "Index", "industry": "Benchmark ETF", "country": "US", "currency": "USD", "aliases": ["S&P 500 ETF"], "meta": {"is_benchmark": True}},
    {"exchange": "NSE", "ticker": "^NSEI", "name": "NIFTY 50", "sector": "Index", "industry": "Benchmark Index", "country": "IN", "currency": "INR", "aliases": ["Nifty", "Nifty 50"], "meta": {"is_index": True}},
    {"exchange": "BSE", "ticker": "^BSESN", "name": "BSE SENSEX", "sector": "Index", "industry": "Benchmark Index", "country": "IN", "currency": "INR", "aliases": ["Sensex"], "meta": {"is_index": True}},
    {"exchange": "NYSE", "ticker": "^GSPC", "name": "S&P 500", "sector": "Index", "industry": "Benchmark Index", "country": "US", "currency": "USD", "aliases": ["S&P 500"], "meta": {"is_index": True}},
    {"exchange": "NASDAQ", "ticker": "^IXIC", "name": "Nasdaq Composite", "sector": "Index", "industry": "Benchmark Index", "country": "US", "currency": "USD", "aliases": ["Nasdaq"], "meta": {"is_index": True}},
    {"exchange": "NYSE", "ticker": "^DJI", "name": "Dow Jones Industrial Average", "sector": "Index", "industry": "Benchmark Index", "country": "US", "currency": "USD", "aliases": ["Dow Jones"], "meta": {"is_index": True}},
    {"exchange": "LSE", "ticker": "^FTSE", "name": "FTSE 100", "sector": "Index", "industry": "Benchmark Index", "country": "GB", "currency": "GBP", "aliases": ["FTSE"], "meta": {"is_index": True}},
    {"exchange": "TSE", "ticker": "^N225", "name": "Nikkei 225", "sector": "Index", "industry": "Benchmark Index", "country": "JP", "currency": "JPY", "aliases": ["Nikkei"], "meta": {"is_index": True}},
    {"exchange": "XETRA", "ticker": "^GDAXI", "name": "DAX", "sector": "Index", "industry": "Benchmark Index", "country": "DE", "currency": "EUR", "aliases": ["DAX"], "meta": {"is_index": True}},
]


def _source(
    key: str,
    name: str,
    category: str,
    connector: str,
    *,
    country: str | None = None,
    website: str | None = None,
    config: dict | None = None,
    auth_type: str = "none",
    secret_ref: str | None = None,
    reliability: str = "B",
    enabled: bool = True,
    interval: int = 300,
    rate_limit: dict | None = None,
    capabilities: dict | None = None,
) -> dict:
    return {
        "key": key,
        "name": name,
        "category": category,
        "country": country,
        "website_url": website,
        "connector": connector,
        "config": config or {},
        "auth_type": auth_type,
        "secret_ref": secret_ref,
        "reliability_level": reliability,
        "enabled": enabled,
        "polling_interval_seconds": interval,
        "rate_limit": rate_limit or {},
        "capabilities": capabilities or {},
    }


def source_definitions() -> list[dict]:
    """Honest source registry: only feeds we can actually reach are enabled."""
    delayed_news = {"realtime": False, "delayed": True, "historical": False, "announcements_only": False, "restricted": False, "requires_auth": False, "full_text_allowed": False, "notes": "Delayed to feed publication cadence; summaries only."}
    official = {"realtime": False, "delayed": True, "historical": True, "announcements_only": True, "restricted": False, "requires_auth": False, "full_text_allowed": False, "notes": "Official disclosure; not a price feed."}
    restricted = {"realtime": False, "delayed": True, "historical": False, "announcements_only": True, "restricted": True, "requires_auth": True, "full_text_allowed": False, "notes": "Requires authorized access; the app does not bypass protections."}
    unavailable = {"realtime": False, "delayed": False, "historical": False, "announcements_only": False, "restricted": True, "requires_auth": True, "full_text_allowed": False, "notes": "No authorized public integration available."}

    return [
        _source(
            "gdelt-global", "GDELT Global News", "news", "gdelt",
            website="https://www.gdeltproject.org/",
            config={
                "query": "(stock OR shares OR earnings OR company OR market) sourcelang:english",
                "timespan": "1h",
                "rate_limit_per_minute": 10,
                "rate_limit_note": "GDELT is free but throttled; keep polling modest.",
            },
            reliability="B", interval=600, capabilities=delayed_news,
            rate_limit={"requests_per_minute": 10, "notes": "Be polite; no bulk backfill without need."},
        ),
        _source(
            "et-markets-rss", "Economic Times Markets (RSS)", "news", "rss", country="IN",
            website="https://economictimes.indiatimes.com/markets",
            config={"feed_url": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"},
            reliability="B", interval=300, capabilities=delayed_news,
        ),
        _source(
            "moneycontrol-rss", "Moneycontrol Latest News (RSS)", "news", "rss", country="IN",
            website="https://www.moneycontrol.com/",
            config={"feed_url": "https://www.moneycontrol.com/rss/latestnews.xml"},
            reliability="B", interval=300, capabilities=delayed_news,
        ),
        _source(
            "business-standard-rss", "Business Standard Markets (RSS)", "news", "rss", country="IN",
            website="https://www.business-standard.com/markets",
            config={"feed_url": "https://www.business-standard.com/rss/markets-106.rss"},
            reliability="B", interval=300, capabilities=delayed_news,
        ),
        _source(
            "mint-markets-rss", "Mint Markets (RSS)", "news", "rss", country="IN",
            website="https://www.livemint.com/market",
            config={"feed_url": "https://www.livemint.com/rss/markets"},
            reliability="B", interval=300, capabilities=delayed_news,
        ),
        _source(
            "cnbc-top-rss", "CNBC Top News (RSS)", "news", "rss", country="US",
            website="https://www.cnbc.com/",
            config={"feed_url": "https://www.cnbc.com/id/100003114/device/rss/rss.html"},
            reliability="B", interval=300, capabilities=delayed_news,
        ),
        _source(
            "yahoo-finance-rss", "Yahoo Finance News (RSS)", "news", "rss", country="US",
            website="https://finance.yahoo.com/",
            config={
                "feed_url": "https://finance.yahoo.com/news/rssindex",
                "verification_note": "Feed returned HTTP 404 during verification; disabled until a permitted working URL is configured.",
            },
            reliability="B", enabled=False, interval=600, capabilities=delayed_news,
        ),
        _source(
            "marketwatch-rss", "MarketWatch Top Stories (RSS)", "news", "rss", country="US",
            website="https://www.marketwatch.com/",
            config={"feed_url": "https://feeds.content.dowjones.io/public/rss/mw_topstories"},
            reliability="B", interval=600, capabilities=delayed_news,
        ),
        _source(
            "reuters-news", "Reuters", "news", "unavailable", country="US",
            website="https://www.reuters.com/", config={"reason": "No open public feed; Reuters content requires a licensed API."},
            reliability="B", enabled=False, capabilities=unavailable,
        ),
        _source(
            "bloomberg-news", "Bloomberg", "news", "unavailable", country="US",
            website="https://www.bloomberg.com/", config={"reason": "No open public feed; Bloomberg content requires a licensed API."},
            reliability="B", enabled=False, capabilities=unavailable,
        ),
        _source(
            "financial-times-news", "Financial Times", "news", "unavailable", country="GB",
            website="https://www.ft.com/", config={"reason": "Paywalled; no permitted public machine feed configured."},
            reliability="B", enabled=False, capabilities=unavailable,
        ),
        _source(
            "sec-edgar-8k", "SEC EDGAR 8-K filings", "exchange", "sec_edgar", country="US",
            website="https://www.sec.gov/edgar", auth_type="user_agent",
            config={"form_type": "8-K", "rate_limit_per_minute": 10},
            reliability="A", interval=900, capabilities=official,
            rate_limit={"requests_per_minute": 10, "notes": "SEC fair-access policy; descriptive User-Agent required."},
        ),
        _source(
            "sec-press-rss", "SEC Press Releases (RSS)", "regulator", "rss", country="US",
            website="https://www.sec.gov/news/pressreleases",
            config={"feed_url": "https://www.sec.gov/news/pressreleases.rss"},
            reliability="A", interval=900, capabilities=delayed_news,
        ),
        _source(
            "fed-press-rss", "Federal Reserve Press Releases (RSS)", "regulator", "rss", country="US",
            website="https://www.federalreserve.gov/newsevents.htm",
            config={"feed_url": "https://www.federalreserve.gov/feeds/press_all.xml"},
            reliability="A", interval=900, capabilities=delayed_news,
        ),
        _source(
            "fda-press-rss", "FDA Press Releases (RSS)", "industry", "rss", country="US",
            website="https://www.fda.gov/news-events/fda-newsroom/press-announcements",
            config={"feed_url": "https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml"},
            reliability="A", interval=1200, capabilities=delayed_news,
        ),
        _source(
            "ecb-press-rss", "European Central Bank Press (RSS)", "regulator", "rss", country="EU",
            website="https://www.ecb.europa.eu/press/html/index.en.html",
            config={"feed_url": "https://www.ecb.europa.eu/rss/press.html"},
            reliability="A", interval=1200, capabilities=delayed_news,
        ),
        _source(
            "rbi-announcements", "Reserve Bank of India", "regulator", "unavailable", country="IN",
            website="https://www.rbi.org.in/", config={"reason": "No stable public machine feed configured; add an approved endpoint."},
            reliability="A", enabled=False, capabilities=unavailable,
        ),
        _source(
            "sebi-announcements", "SEBI", "regulator", "unavailable", country="IN",
            website="https://www.sebi.gov.in/", config={"reason": "No stable public machine feed configured; add an approved endpoint."},
            reliability="A", enabled=False, capabilities=unavailable,
        ),
        _source(
            "us-treasury", "US Treasury", "regulator", "unavailable", country="US",
            website="https://home.treasury.gov/", config={"reason": "Configure an approved Treasury data endpoint to enable."},
            reliability="A", enabled=False, capabilities=unavailable,
        ),
        _source(
            "india-finmin", "Indian Ministry of Finance", "regulator", "unavailable", country="IN",
            website="https://www.finmin.nic.in/", config={"reason": "No approved public machine feed configured; add an authorized endpoint."},
            reliability="A", enabled=False, capabilities=unavailable,
        ),
        _source(
            "uk-fca", "UK Financial Conduct Authority", "regulator", "unavailable", country="GB",
            website="https://www.fca.org.uk/", config={"reason": "No approved public machine feed configured; add an authorized endpoint."},
            reliability="A", enabled=False, capabilities=unavailable,
        ),
        _source(
            "european-commission", "European Commission", "regulator", "unavailable", country="EU",
            website="https://ec.europa.eu/", config={"reason": "No approved public machine feed configured; add an authorized endpoint."},
            reliability="A", enabled=False, capabilities=unavailable,
        ),
        _source(
            "nse-announcements", "NSE Corporate Announcements", "exchange", "nse", country="IN",
            website="https://www.nseindia.com/", config={}, reliability="A", enabled=False, capabilities=restricted,
        ),
        _source(
            "bse-announcements", "BSE Corporate Announcements", "exchange", "bse", country="IN",
            website="https://www.bseindia.com/", config={}, reliability="A", enabled=False, capabilities=restricted,
        ),
        _source(
            "lse-disclosures", "London Stock Exchange Disclosures", "exchange", "exchange_disclosure", country="GB",
            website="https://www.londonstockexchange.com/", config={"exchange_code": "LSE"},
            reliability="A", enabled=False, capabilities=restricted,
        ),
        _source(
            "frankfurter-fx", "ECB Reference FX Rates (Frankfurter)", "macro", "frankfurter",
            website="https://www.frankfurter.app/",
            config={"base": "USD", "symbols": ["INR", "EUR", "GBP", "JPY"]},
            reliability="A", interval=3600,
            capabilities={"realtime": False, "delayed": True, "historical": True, "announcements_only": False, "restricted": False, "requires_auth": False, "full_text_allowed": False, "notes": "Daily ECB reference rates, not real-time FX."},
        ),
        _source(
            "fred-macro", "FRED Macroeconomic Series", "macro", "fred", country="US",
            website="https://fred.stlouisfed.org/", auth_type="api_key", secret_ref="FRED_API_KEY",
            config={"series_ids": ["CPIAUCSL", "FEDFUNDS", "GDP", "UNRATE"]},
            reliability="A", enabled=False, interval=3600,
            capabilities={"realtime": False, "delayed": True, "historical": True, "announcements_only": False, "restricted": False, "requires_auth": True, "full_text_allowed": False, "notes": "Requires a free FRED API key."},
        ),
        _source(
            "finnhub-news", "Finnhub Market News", "news", "finnhub", country="US",
            website="https://finnhub.io/", auth_type="api_key", secret_ref="FINNHUB_API_KEY",
            config={"category": "general"}, reliability="B", enabled=False, interval=300, capabilities=delayed_news,
        ),
        _source(
            "alpha-vantage-news", "Alpha Vantage News & Sentiment", "news", "alpha_vantage", country="US",
            website="https://www.alphavantage.co/", auth_type="api_key", secret_ref="ALPHA_VANTAGE_API_KEY",
            config={}, reliability="B", enabled=False, interval=3600, capabilities=delayed_news,
        ),
        _source(
            "x-finance", "X (Twitter) Finance Search", "social", "x_api",
            website="https://x.com/", auth_type="bearer", secret_ref="X_BEARER_TOKEN",
            config={"query": "(stocks OR earnings OR NSE OR NASDAQ) -is:retweet lang:en"},
            reliability="C", enabled=False, interval=300,
            capabilities={"realtime": False, "delayed": True, "historical": False, "announcements_only": False, "restricted": True, "requires_auth": True, "full_text_allowed": False, "notes": "Optional; requires X API access. Untrusted content."},
        ),
        _source(
            "reddit-stocks", "Reddit r/stocks", "social", "reddit",
            website="https://www.reddit.com/r/stocks/", auth_type="oauth", secret_ref="REDDIT_CLIENT_SECRET",
            config={"subreddit": "stocks"}, reliability="D", enabled=False, interval=600,
            capabilities={"realtime": False, "delayed": True, "historical": False, "announcements_only": False, "restricted": True, "requires_auth": True, "full_text_allowed": False, "notes": "Optional; requires Reddit OAuth. Unverified discussion."},
        ),
        _source(
            "clinicaltrials-oncology", "ClinicalTrials.gov Oncology Studies", "industry", "clinicaltrials", country="US",
            website="https://clinicaltrials.gov/", config={"query": "oncology"},
            reliability="A", interval=3600,
            capabilities={"realtime": False, "delayed": True, "historical": True, "announcements_only": True, "restricted": False, "requires_auth": False, "full_text_allowed": False, "notes": "Official registry metadata; updates lag registrations."},
        ),
    ]


def seed_reference_data(db: Session) -> dict[str, int]:
    counts = {"exchanges": 0, "instruments": 0, "sources": 0}
    for data in EXCHANGES:
        if db.scalar(select(Exchange).where(Exchange.code == data["code"])) is None:
            db.add(Exchange(**data))
            counts["exchanges"] += 1
    db.flush()
    exchange_map = {e.code: e for e in db.scalars(select(Exchange)).all()}

    for data in INSTRUMENTS:
        exchange = exchange_map[data["exchange"]]
        payload = {k: v for k, v in data.items() if k not in {"exchange", "meta"}}
        existing = db.scalar(
            select(Instrument).where(
                Instrument.exchange_id == exchange.id, Instrument.ticker == data["ticker"]
            )
        )
        if existing is None:
            db.add(
                Instrument(
                    **payload,
                    exchange_id=exchange.id,
                    meta=data.get("meta", {}),
                    is_active=True,
                )
            )
            counts["instruments"] += 1
    for data in source_definitions():
        if db.scalar(select(Source).where(Source.key == data["key"])) is None:
            db.add(Source(**data))
            counts["sources"] += 1

    # Baseline model is always available and transparently uncalibrated.
    if db.scalar(select(ModelRegistry).where(ModelRegistry.inference_key == "baseline")) is None:
        db.add(
            ModelRegistry(
                name="baseline-heuristic",
                version="1.0.0",
                kind="baseline",
                inference_key="baseline",
                provider="marketpulse",
                description="Deterministic lexicon + event-category prior. Uncalibrated reference model.",
                weights_license="n/a (rule-based, no weights)",
                training_dataset_license="n/a (no training data)",
                config={"inference_key": "baseline"},
                metrics={},
                is_active=True,
                registered_by="seed",
            )
        )

    from app.services.auth import ensure_bootstrap_owner

    owner = ensure_bootstrap_owner(db)
    if db.scalar(select(UserSettings).where(UserSettings.user_id == owner.id, UserSettings.key == "notifications")) is None:
        db.add(
            UserSettings(
                user_id=owner.id,
                key="notifications",
                value={
                    "min_priority": "HIGH",
                    "min_confidence": 0.55,
                    "min_impact": "medium",
                    "notify_on_model_disagreement": True,
                    "quiet_hours_start": "22:00",
                    "quiet_hours_end": "07:00",
                    "timezone": "Asia/Kolkata",
                    "push_enabled": False,
                },
            )
        )
    db.commit()
    return counts


def seed_watchlist(db: Session) -> None:
    from app.services.auth import ensure_bootstrap_owner

    owner = ensure_bootstrap_owner(db)
    if db.scalar(select(Watchlist).where(Watchlist.user_id == owner.id)) is not None:
        return
    watchlist = Watchlist(user_id=owner.id, name="Core watchlist", description="Starter watchlist", is_default=True)
    db.add(watchlist)
    db.flush()
    for ticker in ("RELIANCE", "AAPL", "NVDA", "^NSEI"):
        instrument = db.scalar(select(Instrument).where(Instrument.ticker == ticker))
        if instrument:
            db.add(WatchlistItem(watchlist_id=watchlist.id, instrument_id=instrument.id))
    db.commit()


def seed_demo_data(db: Session, settings: Settings) -> dict[str, int]:
    """Create clearly-labelled synthetic events, predictions, prices, outcomes.

    Synthetic records are flagged is_synthetic=True everywhere and are excluded
    from real model evaluation by the accuracy/backtest services.
    """
    existing_demo = db.scalar(select(NewsEvent).where(NewsEvent.is_synthetic.is_(True)))
    if existing_demo is not None:
        return {"events": 0, "predictions": 0, "price_bars": 0, "outcomes": 0}

    demo_source = db.scalar(select(Source).where(Source.key == "demo-synthetic"))
    if demo_source is None:
        demo_source = Source(
            key="demo-synthetic",
            name="Demo synthetic source",
            category="demo",
            country=None,
            website_url=None,
            connector="unavailable",
            config={"reason": "Synthetic demo data - not a real provider."},
            auth_type="none",
            polling_interval_seconds=86400,
            rate_limit={},
            reliability_level="D",
            enabled=False,
            capabilities={"realtime": False, "delayed": False, "historical": False, "announcements_only": False, "restricted": False, "requires_auth": False, "full_text_allowed": False, "notes": DEMO_WARNING},
        )
        db.add(demo_source)
        db.flush()

    # Deterministic synthetic price series for demo instruments.
    rng = random.Random(42)
    instrument_map = {
        i.ticker: i for i in db.scalars(select(Instrument)).all()
    }
    price_targets = ["AAPL", "RELIANCE", "^NSEI", "SPY", "NVDA"]
    price_count = 0
    now = utcnow().replace(hour=12, minute=0, second=0, microsecond=0)
    for ticker in price_targets:
        instrument = instrument_map.get(ticker)
        if instrument is None:
            continue
        base = {"AAPL": 190.0, "RELIANCE": 2900.0, "^NSEI": 22000.0, "SPY": 550.0, "NVDA": 900.0}.get(ticker, 100.0)
        price = base
        for day_offset in range(120, 0, -1):
            ts = now - timedelta(days=day_offset)
            drift = rng.gauss(0.0004, 0.012)
            price = max(1.0, price * (1 + drift))
            open_ = price * (1 + rng.gauss(0, 0.003))
            close = price
            high = max(open_, close) * (1 + abs(rng.gauss(0, 0.004)))
            low = min(open_, close) * (1 - abs(rng.gauss(0, 0.004)))
            db.add(
                PriceBar(
                    instrument_id=instrument.id,
                    interval="1d",
                    timestamp=ts,
                    open=round(open_, 2),
                    high=round(high, 2),
                    low=round(low, 2),
                    close=round(close, 2),
                    adj_close=round(close, 2),
                    volume=float(rng.randint(100_000, 5_000_000)),
                    currency=instrument.currency,
                    source="demo-synthetic",
                    is_synthetic=True,
                    meta={"warning": DEMO_WARNING},
                )
            )
            price_count += 1
    db.flush()

    demo_events = [
        ("[DEMO] Apple beats quarterly earnings expectations", "earnings_surprise", "positive", 0.6, "AAPL", "Apple reported stronger-than-expected quarterly results. " + DEMO_WARNING),
        ("[DEMO] Reliance announces major new energy acquisition", "acquisition", "positive", 0.4, "RELIANCE", "Reliance announced an acquisition in its energy division. " + DEMO_WARNING),
        ("[DEMO] Nvidia faces supply-chain disruption warning", "supply_chain_disruption", "negative", -0.5, "NVDA", "A component shortage could affect near-term deliveries. " + DEMO_WARNING),
        ("[DEMO] Probe announced into Indian banking sector practices", "regulatory_investigation", "negative", -0.3, "HDFCBANK", "Regulatory review of banking practices. " + DEMO_WARNING),
        ("[DEMO] NIFTY 50 index hits record high on foreign inflows", "institutional_investment", "positive", 0.3, "^NSEI", "Index milestone on institutional buying. " + DEMO_WARNING),
    ]
    created_events: list[NewsEvent] = []
    # Mix of recent (pending outcome) and older (evaluable) demo events.
    demo_offsets_days = [1, 3, 5, 10, 20]
    for idx, (headline, category, sentiment, score, ticker, summary) in enumerate(demo_events):
        instrument = instrument_map.get(ticker)
        published = now - timedelta(days=demo_offsets_days[idx])
        digest = hashlib.sha256(f"demo:{headline}".encode()).hexdigest()
        raw = RawDocument(
            source_id=demo_source.id,
            external_id=f"demo-{idx}",
            url=None,
            title=headline,
            summary=summary,
            published_at=published,
            published_at_original=published.isoformat(),
            original_timezone="UTC",
            first_seen_at=published,
            content_hash=digest,
            raw_payload={"demo": True, "warning": DEMO_WARNING},
            status="processed",
        )
        db.add(raw)
        db.flush()
        event = NewsEvent(
            raw_document_id=raw.id,
            source_id=demo_source.id,
            headline=headline,
            summary=summary,
            url=None,
            published_at=published,
            published_at_original=published.isoformat(),
            original_timezone="UTC",
            first_seen_at=published,
            content_hash=digest,
            dedup_group=digest[:16],
            event_category=category,
            country=instrument.country if instrument else None,
            industries=[instrument.industry] if instrument and instrument.industry else [],
            sentiment=sentiment,
            novelty_score=0.8,
            evidence_quality=0.4,
            status="processed",
            is_synthetic=True,
            meta={
                "demo": True,
                "warning": DEMO_WARNING,
                "sentiment_score": score,
                "impact_prior": 0.7 if category in {"earnings_surprise", "regulatory_investigation"} else 0.5,
                "matched_keywords": ["demo"],
                "provider_payload": {"demo": True},
            },
        )
        db.add(event)
        db.flush()
        if instrument:
            db.add(
                EventEntity(
                    event_id=event.id,
                    instrument_id=instrument.id,
                    role="subject",
                    relevance=0.8,
                    sentiment=sentiment,
                    confidence=0.7,
                    mapping_class="DIRECT",
                    evidence={"demo": True, "method": "seeded_demo"},
                    review_status="AUTO",
                )
            )
        created_events.append(event)
    db.commit()

    predictor = PredictionService(db, settings)
    prediction_ids: list[str] = []
    for event in created_events:
        result = predictor.predict_event(event, horizon_days=3, model_keys=["baseline"])
        prediction_ids.extend(p.id for p in result.created)
    db.commit()

    # Evaluate demo predictions against synthetic prices (explicitly allowed and flagged).
    from app.services.outcomes import OutcomeService

    outcome_service = OutcomeService(db, settings)
    outcomes = 0
    for prediction_id in prediction_ids:
        prediction = db.get(Prediction, prediction_id)
        if prediction is None:
            continue
        try:
            with db.begin_nested():
                outcome_service.evaluate_prediction(prediction, allow_synthetic=True)
            outcomes += 1
        except Exception:
            continue  # e.g. no synthetic price series for that instrument
    db.commit()
    return {
        "events": len(created_events),
        "predictions": len(prediction_ids),
        "price_bars": price_count,
        "outcomes": outcomes,
    }
