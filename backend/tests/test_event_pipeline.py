"""End-to-end event processing with a fake connector (no network)."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select

from app.connectors.base import BaseConnector, NormalizedDocument, ProviderCapabilities
from app.core.config import get_settings
from app.models.ai import Prediction
from app.models.events import EventEntity, NewsEvent
from app.models.sources import Source
from app.services.ingestion import IngestionService


class FakeConnector(BaseConnector):
    key = "fake"
    display_name = "Fake test connector"
    capabilities = ProviderCapabilities(notes="test-only connector")

    async def fetch_updates(self, since=None, limit=50):
        published = datetime.now(timezone.utc).replace(microsecond=0)
        return [
            NormalizedDocument(
                external_id="fake-1",
                url="https://example.com/apple-earnings",
                title="Apple beats quarterly earnings expectations",
                summary="Apple reported stronger revenue.",
                published_at=published,
                published_at_original=published.isoformat(),
            ),
            # Different provider id, same content -> exact duplicate downstream.
            NormalizedDocument(
                external_id="fake-2",
                url="https://example.com/apple-earnings",
                title="Apple beats quarterly earnings expectations",
                summary="Apple reported stronger revenue.",
                published_at=published,
                published_at_original=published.isoformat(),
            ),
        ]

    def normalize(self, raw):
        raise NotImplementedError


async def test_ingestion_creates_event_entities_and_prediction(seeded_db):
    db = seeded_db
    source = db.scalar(select(Source).where(Source.key == "gdelt-global"))
    service = IngestionService(db, get_settings(), connector_factory=lambda s, st: FakeConnector(s, st))

    run = await service.run_source(source, limit=10, auto_predict=True)

    assert run.status == "success"
    assert run.documents_found == 2
    assert run.documents_ingested == 1
    assert run.duplicates == 1
    assert run.errors == 0

    # Exact-duplicate coverage is preserved as a clustered second report
    # (its own source/timestamp), but only the primary report is predicted on.
    events = db.scalars(select(NewsEvent).where(NewsEvent.headline.like("Apple beats%"))).all()
    assert len(events) == 2
    assert events[0].cluster_id is not None and events[0].cluster_id == events[1].cluster_id
    assert {e.cluster_relation for e in events} == {"primary", "duplicate_coverage"}
    event = next(e for e in events if e.cluster_relation == "primary")
    entities = db.scalars(select(EventEntity).where(EventEntity.event_id == event.id)).all()
    assert len(entities) == 1

    predictions = db.scalars(select(Prediction).where(Prediction.event_id == event.id)).all()
    assert len(predictions) == 1
    prediction = predictions[0]
    assert abs(prediction.p_bullish + prediction.p_bearish + prediction.p_neutral - 1) < 0.01
    assert prediction.is_calibrated is False


async def test_disabled_source_is_skipped(seeded_db):
    db = seeded_db
    source = db.scalar(select(Source).where(Source.key == "reuters-news"))
    assert source.enabled is False
    service = IngestionService(db, get_settings(), connector_factory=lambda s, st: FakeConnector(s, st))
    run = await service.run_source(source)
    assert run.status == "skipped"


async def test_connector_unavailable_is_recorded_not_faked(seeded_db):
    db = seeded_db
    source = db.scalar(select(Source).where(Source.key == "nse-announcements"))
    source.enabled = True
    db.commit()
    service = IngestionService(db, get_settings())  # real NSE connector with no endpoint
    run = await service.run_source(source)
    assert run.status == "skipped"
    assert "authorized" in (run.error_message or "").lower()
    assert db.scalar(select(func.count()).select_from(NewsEvent)) is not None
