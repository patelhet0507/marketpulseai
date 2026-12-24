"""Event-to-company mapping classes, confidence, evidence and parent/subsidiary handling."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from app.connectors.base import NormalizedDocument
from app.core.config import get_settings
from app.models.events import EventEntity, EventRelationship
from app.models.market import Exchange, Instrument
from app.models.sources import Source
from app.services.entities import InstrumentRef, extract_entities
from app.services.event_processing import EventProcessor

UNIVERSE = [
    InstrumentRef("aapl", "AAPL", "Apple Inc.", "NASDAQ", aliases=("Apple",), sector="Technology", asset_type="equity"),
    InstrumentRef("nifty", "^NSEI", "NIFTY 50", "NSE", aliases=("Nifty",), sector="Index", asset_type="index", is_benchmark=True),
    InstrumentRef("hdfc", "HDFCBANK", "HDFC Bank Ltd", "NSE", aliases=("HDFC Bank",), sector="Financials"),
    InstrumentRef("sub", "SUBCO", "Subsidiary Co Ltd", "NSE", aliases=("SubCo",), parent_instrument_id="parent"),
]


def test_direct_mapping_for_headline_subject():
    matches = extract_entities("Apple beats earnings", UNIVERSE, headline="Apple beats earnings")
    apple = next(m for m in matches if m.instrument_id == "aapl")
    assert apple.mapping_class == "DIRECT"
    assert apple.role == "subject"
    assert 0 < apple.confidence <= 1
    assert apple.evidence["headline_match"] is True
    assert apple.evidence["method"] == "lexical_exact_word_boundary"


def test_ticker_only_mention_is_unverified():
    matches = extract_entities("AAPL shares rose", UNIVERSE, headline="Markets rally")
    apple = next(m for m in matches if m.instrument_id == "aapl")
    assert apple.evidence["match_type"] == "ticker"
    assert apple.mapping_class == "UNVERIFIED"


def test_supplier_role_is_indirect():
    matches = extract_entities(
        "Apple supplier expands capacity", UNIVERSE, headline="Apple supplier expands capacity"
    )
    apple = next(m for m in matches if m.instrument_id == "aapl")
    assert apple.role == "supplier"
    assert apple.mapping_class == "INDIRECT"


def test_macro_index_is_market_wide():
    matches = extract_entities(
        "Nifty 50 gains after Fed decision",
        UNIVERSE,
        headline="Fed cuts interest rates",
        event_category="interest_rate_change",
    )
    nifty = next(m for m in matches if m.instrument_id == "nifty")
    assert nifty.mapping_class == "MARKET_WIDE"


def test_sector_level_mapping():
    matches = extract_entities(
        "HDFC Bank gains as banking stocks rally",
        UNIVERSE,
        headline="Banking stocks rally",
        sector_hint="Financials",
    )
    hdfc = next(m for m in matches if m.instrument_id == "hdfc")
    assert hdfc.mapping_class == "SECTOR_LEVEL"


def test_grade_d_body_mention_is_unverified():
    matches = extract_entities(
        "Apple was mentioned in passing", UNIVERSE, headline="Markets mixed", source_reliability="D"
    )
    apple = next(m for m in matches if m.instrument_id == "aapl")
    assert apple.mapping_class == "UNVERIFIED"


def test_parent_and_subsidiary_remain_distinct(seeded_db):
    db = seeded_db
    exchange = db.scalar(select(Exchange).where(Exchange.code == "NSE"))
    parent = Instrument(
        ticker="PARENTCO", name="Parent Co Ltd", exchange_id=exchange.id,
        aliases=["ParentCo"], country="IN", currency="INR", asset_type="equity", status="active",
    )
    db.add(parent)
    db.flush()
    subsidiary = Instrument(
        ticker="SUBCO", name="Subsidiary Co Ltd", exchange_id=exchange.id,
        aliases=["SubCo"], country="IN", currency="INR", asset_type="equity", status="active",
        parent_instrument_id=parent.id,
    )
    db.add(subsidiary)
    db.commit()

    source = db.scalar(select(Source).where(Source.key == "gdelt-global"))
    document = NormalizedDocument(
        external_id="parent-sub-test",
        url="https://example.com/parent-sub",
        title="ParentCo reports strong results for subsidiary SubCo",
        summary="SubCo grew revenue while the parent remained stable.",
        published_at=datetime.now(timezone.utc),
        published_at_original=datetime.now(timezone.utc).isoformat(),
    )
    result = EventProcessor(db, get_settings()).process(source, document)
    assert result.status == "created"
    entities = db.scalars(select(EventEntity).where(EventEntity.event_id == result.event.id)).all()
    instrument_ids = {entity.instrument_id for entity in entities}
    assert parent.id in instrument_ids
    assert subsidiary.id in instrument_ids
    assert len(instrument_ids) == len(entities) >= 2  # never merged

    relations = db.scalars(
        select(EventRelationship).where(
            EventRelationship.event_id == result.event.id,
            EventRelationship.relationship_type == "subsidiary_of",
        )
    ).all()
    assert relations, "explicit parent/subsidiary edge expected"
    assert any(
        relation.from_entity_id
        == next(e.id for e in entities if e.instrument_id == subsidiary.id)
        and relation.to_entity_id == next(e.id for e in entities if e.instrument_id == parent.id)
        for relation in relations
    )
