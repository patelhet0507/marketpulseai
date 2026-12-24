"""Test configuration.

Environment variables are set before importing the application so the
settings singleton and database engine point at an isolated test database.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TEST_DIR = Path(tempfile.mkdtemp(prefix="marketpulse-tests-"))
os.environ.update(
    {
        "ENVIRONMENT": "test",
        "DATABASE_URL": f"sqlite:///{(_TEST_DIR / 'test.db').as_posix()}",
        "RATE_LIMIT_ENABLED": "false",
        "SCHEDULER_ENABLED": "false",
        "API_KEY": "",
        "EXPERIMENT_TOKEN": "test-experiment-token",
        "SEC_USER_AGENT": "MarketPulseAI tests@example.com",
        "DEMO_MODE": "false",
    }
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def db():
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client(db):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def seeded_db(db):
    from app.db.seed import seed_reference_data, seed_watchlist

    seed_reference_data(db)
    seed_watchlist(db)
    return db


@pytest.fixture()
def demo_db(seeded_db):
    from app.db.seed import seed_demo_data

    seed_demo_data(seeded_db, get_settings())
    return seeded_db


@pytest.fixture()
def experiment_headers():
    return {"Authorization": "Bearer test-experiment-token"}


@pytest.fixture()
def add_price_bars(seeded_db):
    """Insert explicit daily bars: rows = [(date, close), ...]."""
    from datetime import datetime, time, timezone

    from sqlalchemy import select

    from app.models.market import Instrument, PriceBar

    def _add(
        ticker: str,
        rows,
        *,
        synthetic: bool = False,
        with_adj: bool = True,
        source: str = "test-fixture",
        adj_closes: list[float | None] | None = None,
    ):
        db = seeded_db
        instrument = db.scalar(select(Instrument).where(Instrument.ticker == ticker))
        assert instrument is not None, f"missing seeded instrument {ticker}"
        for index, (day, close) in enumerate(rows):
            stamp = datetime.combine(day, time(12, 0), tzinfo=timezone.utc)
            adj_close = (
                adj_closes[index]
                if adj_closes is not None
                else (close if with_adj else None)
            )
            db.add(
                PriceBar(
                    instrument_id=instrument.id,
                    interval="1d",
                    timestamp=stamp,
                    open=close,
                    high=close * 1.01,
                    low=close * 0.99,
                    close=close,
                    adj_close=adj_close,
                    volume=1000,
                    currency=instrument.currency,
                    source=source,
                    is_synthetic=synthetic,
                    collected_at=stamp,
                    trading_date=day,
                    validation_status="VALID",
                )
            )
        db.commit()
        return instrument

    return _add


@pytest.fixture()
def make_prediction(seeded_db):
    from app.services.predictions import PredictionService

    def _make(event, horizon: int = 3, model_keys: list[str] | None = None):
        result = PredictionService(seeded_db, get_settings()).predict_event(
            event, horizon_days=horizon, model_keys=model_keys or ["baseline"]
        )
        assert result.created, f"no prediction created: {result.skipped}"
        seeded_db.commit()  # visible to API test clients using their own session
        return result.created[0]

    return _make


@pytest.fixture()
def add_calendar_days(seeded_db):
    """Upsert exchange calendar rows: {date: is_trading_day}."""
    from sqlalchemy import select

    from app.models.market import Exchange, MarketCalendar

    def _add(exchange_code: str, days: dict):
        db = seeded_db
        exchange = db.scalar(select(Exchange).where(Exchange.code == exchange_code))
        assert exchange is not None
        for day, is_trading in days.items():
            row = db.scalar(
                select(MarketCalendar).where(
                    MarketCalendar.exchange_id == exchange.id,
                    MarketCalendar.calendar_date == day,
                )
            )
            if row is None:
                db.add(
                    MarketCalendar(
                        exchange_id=exchange.id,
                        calendar_date=day,
                        is_trading_day=is_trading,
                        holiday_name=None if is_trading else "Test holiday",
                    )
                )
            else:
                row.is_trading_day = is_trading
        db.commit()

    return _add


@pytest.fixture()
def make_event(seeded_db):
    """Create a real (non-synthetic) event with one entity for service tests."""
    import uuid
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from app.models.events import EventEntity, NewsEvent, RawDocument
    from app.models.market import Instrument
    from app.models.sources import Source
    from app.services.dedup import content_hash

    def _make(
        *,
        headline: str | None = None,
        ticker: str = "AAPL",
        category: str = "earnings_surprise",
        sentiment: str = "positive",
        sentiment_score: float = 0.5,
        relevance: float = 0.8,
        role: str = "subject",
        published_at: datetime | None = None,
        synthetic: bool = False,
    ) -> NewsEvent:
        db = seeded_db
        headline = headline or f"Apple beats earnings expectations {uuid.uuid4().hex[:6]}"
        published = published_at or (datetime.now(timezone.utc) - timedelta(days=10))
        instrument = db.scalar(select(Instrument).where(Instrument.ticker == ticker))
        assert instrument is not None, f"missing seeded instrument {ticker}"
        source = db.scalar(select(Source).where(Source.key == "gdelt-global"))
        assert source is not None
        digest = content_hash(headline, uuid.uuid4().hex)
        raw = RawDocument(
            source_id=source.id,
            external_id=uuid.uuid4().hex,
            url="https://example.com/news/item",
            title=headline,
            summary="Test summary",
            published_at=published,
            first_seen_at=published,
            content_hash=digest,
            raw_payload={},
            status="processed",
        )
        db.add(raw)
        db.flush()
        event = NewsEvent(
            raw_document_id=raw.id,
            source_id=source.id,
            headline=headline,
            summary="Test summary",
            url="https://example.com/news/item",
            published_at=published,
            first_seen_at=published,
            content_hash=digest,
            event_category=category,
            country=instrument.country,
            sentiment=sentiment,
            novelty_score=0.8,
            evidence_quality=0.8,
            status="processed",
            is_synthetic=synthetic,
            meta={"sentiment_score": sentiment_score, "impact_prior": 0.7, "provider_payload": {}},
        )
        db.add(event)
        db.flush()
        db.add(
            EventEntity(
                event_id=event.id,
                instrument_id=instrument.id,
                role=role,
                relevance=relevance,
                sentiment=sentiment,
                confidence=0.8,
                mapping_class="DIRECT",
                evidence={"test_fixture": True},
                review_status="AUTO",
            )
        )
        db.commit()
        return event

    return _make
