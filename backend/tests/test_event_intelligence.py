"""Advanced Event Intelligence v1: resolution, ambiguity, clustering, mentions.

Offline only (seeded reference data + fake documents). Pins the integrity
rules: ambiguous surface forms are never guessed, duplicate coverage is
preserved as clustered reports instead of being dropped, non-instrument
mentions stay explicitly unresolved, and review corrections are append-only
(the original extracted values are never rewritten).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.connectors.base import NormalizedDocument
from app.core.config import get_settings
from app.core.errors import ValidationFailure
from app.models.events import EventEntity, EventEntityMention, NewsEvent, RawDocument
from app.models.market import Instrument
from app.models.sources import Source
from app.schemas.user import ReviewActionCreate
from app.services.clustering import relation_for
from app.services.entities import InstrumentRef, extract_entities, extract_mentions
from app.services.event_processing import EventProcessor
from app.services.imports import import_instruments_csv
from app.services.review import create_review_action, item_history
from app.services.taxonomy import CATEGORY_BY_KEY, classify_text


T0 = datetime(2026, 9, 1, 9, 0, tzinfo=timezone.utc)


def _source(db, key: str, reliability: str = "B") -> Source:
    source = Source(
        key=key,
        name=f"Test Wire {key}",
        category="news",
        connector="fake",
        reliability_level=reliability,
        enabled=True,
    )
    db.add(source)
    db.commit()
    return source


def _doc(external_id: str, title: str, summary: str, published: datetime, **kw) -> NormalizedDocument:
    return NormalizedDocument(
        external_id=external_id,
        url=f"https://example.com/{external_id}",
        title=title,
        summary=summary,
        published_at=published,
        published_at_original=kw.pop("published_at_original", published.isoformat()),
        **kw,
    )


APPLE_TITLE = "Apple beats quarterly earnings expectations with strong iPhone sales growth"
APPLE_SUMMARY = "Apple reported earnings beat as revenue growth surprised analysts on strong demand."


# --------------------------------------------------------------------------- #
# Alias / abbreviation resolution (unit, no DB)
# --------------------------------------------------------------------------- #


def test_normalized_name_and_abbreviation_resolution():
    universe = [
        InstrumentRef("1", "RELIANCE", "Reliance Industries Ltd", "NSE", aliases=("Reliance",)),
        InstrumentRef("2", "TCS.NS", "Tata Consultancy Services Ltd", "NSE", aliases=()),
    ]
    matches = extract_entities(
        "Reliance Industries reported refining gains while TCS won client orders",
        universe,
    )
    by_id = {m.instrument_id: m for m in matches}
    assert by_id["1"].evidence["match_type"] == "normalized_name"
    assert by_id["1"].evidence["resolution_state"] == "matched"
    assert "Reliance Industries" in by_id["1"].evidence["excerpt"]
    assert by_id["2"].evidence["match_type"] == "abbreviation"
    assert by_id["2"].matched_alias == "TCS"

    lowercase = extract_entities("tcs won client orders today", universe)
    assert all(m.instrument_id != "2" for m in lowercase)


def test_ambiguous_shared_alias_is_never_guessed():
    universe = [
        InstrumentRef("1", "AAA", "Alpha Atlas Ltd", "NSE", aliases=("Atlas",)),
        InstrumentRef("2", "BBB", "Beta Atlas Ltd", "BSE", aliases=("Atlas",)),
    ]
    matches = extract_entities(
        "Atlas announces quarterly results",
        universe,
        headline="Atlas announces quarterly results",
    )
    assert len(matches) == 1
    match = matches[0]
    assert match.resolution_state == "ambiguous"
    assert match.mapping_class == "UNVERIFIED"  # headline subject would be DIRECT if guessed
    assert match.confidence <= 0.45
    candidates = {c["ticker"] for c in match.ambiguous_candidates}
    assert candidates == {"AAA", "BBB"}
    assert match.evidence["resolution_state"] == "ambiguous"
    assert "held UNVERIFIED" in match.evidence["rationale"]


def test_cross_exchange_ticker_collision_is_ambiguous():
    universe = [
        InstrumentRef("1", "DUALCO", "Dual Listed Co", "NSE"),
        InstrumentRef("2", "DUALCO", "Dual Listed Co", "BSE"),
    ]
    matches = extract_entities("DUALCO rises after results", universe)
    assert len(matches) == 1
    match = matches[0]
    assert match.resolution_state == "ambiguous"
    assert {c["exchange"] for c in match.ambiguous_candidates} == {"NSE", "BSE"}


def test_full_name_disambiguates_shared_alias():
    universe = [
        InstrumentRef("1", "AAA", "Alpha Atlas Ltd", "NSE", aliases=("Atlas",)),
        InstrumentRef("2", "BBB", "Beta Atlas Ltd", "BSE", aliases=("Atlas",)),
    ]
    matches = extract_entities(
        "Beta Atlas Ltd announces results",
        universe,
        headline="Beta Atlas Ltd announces results",
    )
    assert len(matches) == 1
    match = matches[0]
    assert match.instrument_id == "2"
    assert match.resolution_state == "matched"
    assert match.mapping_class == "DIRECT"


def test_non_instrument_mentions_are_unresolved_text_evidence():
    universe = [
        InstrumentRef("1", "HDFCBANK", "HDFC Bank Ltd", "NSE", sector="Technology", country="IN"),
    ]
    text = (
        "SEBI and RBI officials met technology sector leaders in India as HDFC Bank earnings beat "
        "expectations. Chief Executive Officer Sandeep Bakhshi said growth surprised analysts."
    )
    mentions = extract_mentions(text, universe)
    by_type = {}
    for mention in mentions:
        by_type.setdefault(mention.mention_type, []).append(mention)
    assert {m.mention_text for m in by_type["regulator"]} >= {
        "Securities and Exchange Board of India",
        "Reserve Bank of India",
    }
    assert by_type["executive"][0].mention_text == "Sandeep Bakhshi"
    assert by_type["executive"][0].evidence["title"] == "Chief Executive Officer"
    assert any(m.evidence.get("country_code") == "IN" for m in by_type["country"])
    assert by_type["sector"][0].evidence["sector"] == "Technology"
    assert all(m.resolution_state == "unresolved" for m in mentions)
    assert all(m.resolved_instrument_id is None for m in mentions)
    assert all(m.evidence["excerpt"] for m in mentions)


# --------------------------------------------------------------------------- #
# Taxonomy
# --------------------------------------------------------------------------- #


def test_taxonomy_regulation_litigation_and_macro():
    regulation = classify_text(
        "SEBI notifies new regulation and draft rules for market intermediaries",
        headline="SEBI notifies new regulation and draft rules for market intermediaries",
    )
    assert regulation.category == "regulation"

    litigation = classify_text(
        "Shareholders file class action lawsuit in court against the company",
        headline="Shareholders file class action lawsuit in court",
    )
    assert litigation.category == "lawsuit"
    assert CATEGORY_BY_KEY["lawsuit"].label == "Litigation / lawsuit"

    macro = classify_text(
        "GDP growth beats forecast as PMI rises and payroll data improves",
        headline="GDP growth beats forecast as PMI rises",
    )
    assert macro.category == "macro_release"

    earnings = classify_text(
        "Company reports earnings beat as profit jumps on record revenue",
        headline="Earnings beat: profit jumps",
    )
    assert earnings.category == "earnings_surprise"
    assert CATEGORY_BY_KEY["geopolitical"].label == "Geopolitical developments"


def test_relation_for_conflicting_and_cues():
    anchor = NewsEvent(
        headline=APPLE_TITLE,
        event_category="earnings_surprise",
        sentiment="positive",
        content_hash="x",
        published_at=T0,
        published_at_original=T0.isoformat(),
        first_seen_at=T0,
        raw_document_id="raw-1",
        source_id="src-1",
    )
    conflicting = relation_for(
        headline=APPLE_TITLE,
        summary="Completely different developer claim about the same headline facts today.",
        category="lawsuit",
        sentiment="negative",
        anchor=anchor,
    )
    assert conflicting == "conflicting"
    correction = relation_for(
        headline=f"Correction: {APPLE_TITLE}",
        summary=APPLE_SUMMARY,
        category="lawsuit",
        sentiment="negative",
        anchor=anchor,
    )
    assert correction == "correction"  # cue wins over label mismatch
    update = relation_for(
        headline=f"Update: {APPLE_TITLE}",
        summary=APPLE_SUMMARY,
        category="earnings_surprise",
        sentiment="positive",
        anchor=anchor,
    )
    assert update == "update"


# --------------------------------------------------------------------------- #
# Processor: clustering preserves every report
# --------------------------------------------------------------------------- #


def test_processor_clusters_duplicate_and_correction_coverage(seeded_db):
    db = seeded_db
    settings = get_settings()
    wire_a = _source(db, "wire-a")
    wire_b = _source(db, "wire-b")
    processor = EventProcessor(db, settings)

    first = processor.process(wire_a, _doc(
        "a-1", APPLE_TITLE, APPLE_SUMMARY, T0,
        published_at_original="2026-09-01T14:30:00+05:30", original_timezone="Asia/Kolkata",
    ))
    assert first.status == "created"
    assert first.event.cluster_relation == "primary"
    db.commit()

    duplicate = processor.process(wire_b, _doc(
        "b-1", APPLE_TITLE,
        "Apple reported earnings beat as revenue growth surprised analysts on strong global demand.",
        T0 + timedelta(hours=2),
    ))
    assert duplicate.status == "duplicate"  # no predictions are run for copies
    assert duplicate.event is not None
    assert duplicate.event.id != first.event.id
    assert duplicate.event.cluster_id == first.event.cluster_id
    assert duplicate.event.cluster_relation == "duplicate_coverage"
    assert duplicate.event.source_id == wire_b.id
    db.commit()

    correction = processor.process(wire_b, _doc(
        "b-2", f"Correction: {APPLE_TITLE}",
        "Apple reported earnings beat as revenue growth surprised analysts on strong demand worldwide here.",
        T0 + timedelta(hours=5),
    ))
    assert correction.status == "duplicate"
    assert correction.event.cluster_id == first.event.cluster_id
    assert correction.event.cluster_relation == "correction"
    db.commit()

    # Every original report is preserved with its own timestamps.
    raws = db.scalars(select(RawDocument).order_by(RawDocument.first_seen_at)).all()
    ours = [r for r in raws if r.external_id in {"a-1", "b-1", "b-2"}]
    assert len(ours) == 3
    first_raw = next(r for r in ours if r.external_id == "a-1")
    assert first_raw.published_at_original == "2026-09-01T14:30:00+05:30"
    assert first_raw.original_timezone == "Asia/Kolkata"
    assert first_raw.status == "processed"
    dup_raw = next(r for r in ours if r.external_id == "b-1")
    assert dup_raw.status == "duplicate"
    assert "duplicate_coverage" in (dup_raw.error or "")


def test_cluster_timeline_endpoint_and_legacy_event(seeded_db, client, make_event):
    db = seeded_db
    processor = EventProcessor(db, get_settings())
    wire_a = _source(db, "wire-c")
    wire_b = _source(db, "wire-d")
    first = processor.process(wire_a, _doc("c-1", APPLE_TITLE, APPLE_SUMMARY, T0))
    db.commit()
    second = processor.process(wire_b, _doc(
        "d-1", APPLE_TITLE,
        "Apple reported earnings beat as revenue growth surprised analysts on strong global demand.",
        T0 + timedelta(hours=3),
    ))
    db.commit()

    response = client.get(f"/api/events/{second.event.id}/cluster")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["relation"] == "duplicate_coverage"
    assert body["cluster"]["id"] == first.event.cluster_id
    assert body["cluster"]["member_count"] == 2
    assert body["cluster"]["source_count"] == 2
    assert [m["id"] for m in body["members"]] == [first.event.id, second.event.id]
    assert body["members"][0]["cluster_relation"] == "primary"

    assert client.get("/api/events/does-not-exist/cluster").status_code == 404

    legacy = make_event(headline="Legacy unclustered Apple tale xyz")
    legacy_body = client.get(f"/api/events/{legacy.id}/cluster").json()
    assert legacy_body["cluster"] is None
    assert legacy_body["relation"] == "unclustered_legacy"
    assert len(legacy_body["members"]) == 1


def test_processor_persists_unresolved_mentions(seeded_db):
    db = seeded_db
    wire = _source(db, "wire-e")
    processor = EventProcessor(db, get_settings())
    result = processor.process(wire, _doc(
        "e-1",
        "SEBI meets RBI officials as Apple earnings beat expectations",
        "Chief Executive Officer Tim Cook said Apple launched the WonderPhone in India "
        "as revenue growth surprised technology sector analysts.",
        T0,
    ))
    assert result.status == "created"
    db.commit()
    mentions = db.scalars(
        select(EventEntityMention).where(EventEntityMention.event_id == result.event.id)
    ).all()
    by_type = {m.mention_type for m in mentions}
    assert {"regulator", "executive", "country", "product"} <= by_type
    assert all(m.resolution_state == "unresolved" for m in mentions)
    assert all(m.resolved_instrument_id is None for m in mentions)
    product = next(m for m in mentions if m.mention_type == "product")
    assert product.confidence < 0.6  # pattern-only cues go to the review queue

    detail = client_detail(db, result.event.id)
    assert detail is not None


def client_detail(db, event_id):
    from app.services.serializers import serialize_event_detail

    event = db.get(NewsEvent, event_id)
    detail = serialize_event_detail(db, event)
    types = {m.mention_type for m in detail.entity_mentions}
    assert "executive" in types
    assert detail.cluster is not None
    assert detail.cluster.member_count == 1
    return detail


def test_ambiguous_alias_via_processor_stays_unverified(seeded_db):
    db = seeded_db
    header = "ticker,name,exchange,aliases,asset_type,country,currency\n"
    report = import_instruments_csv(
        db,
        header
        + "AMBONE,Ambiguous One Ltd,NSE,Atlas,equity,IN,INR\n"
        + "AMBTWO,Ambiguous Two Ltd,BSE,Atlas,equity,IN,INR\n",
    )
    assert report.imported == 2

    wire = _source(db, "wire-f")
    processor = EventProcessor(db, get_settings())
    result = processor.process(wire, _doc(
        "f-1", "Atlas announces quarterly results", "Atlas reported results for the quarter today.", T0,
    ))
    assert result.status == "created"
    db.commit()
    entities = db.scalars(select(EventEntity).where(EventEntity.event_id == result.event.id)).all()
    ambiguous = [e for e in entities if e.evidence.get("resolution_state") == "ambiguous"]
    assert len(ambiguous) == 1
    entity = ambiguous[0]
    assert entity.mapping_class == "UNVERIFIED"
    assert entity.review_status == "NEEDS_REVIEW"
    assert entity.confidence <= 0.45
    assert {c["ticker"] for c in entity.evidence["ambiguous_candidates"]} == {"AMBONE", "AMBTWO"}


def test_low_reliability_ticker_only_mention_stays_unverified(seeded_db):
    db = seeded_db
    wire = _source(db, "wire-g", reliability="D")
    processor = EventProcessor(db, get_settings())
    result = processor.process(wire, _doc(
        "g-1",
        "Markets churn as investors watch large technology shares trade heavily",
        "Traders said AAPL shares wavered during the session while indexes held steady overall.",
        T0,
    ))
    assert result.status == "created"
    db.commit()
    entity = db.scalar(
        select(EventEntity).where(
            EventEntity.event_id == result.event.id,
            EventEntity.instrument_id == select(Instrument.id).where(Instrument.ticker == "AAPL").scalar_subquery(),
        )
    )
    assert entity is not None
    assert entity.mapping_class == "UNVERIFIED"
    assert entity.review_status == "NEEDS_REVIEW"


# --------------------------------------------------------------------------- #
# Human review: append-only, originals preserved
# --------------------------------------------------------------------------- #


def test_mention_review_correction_is_append_only(seeded_db):
    db = seeded_db
    wire = _source(db, "wire-h")
    processor = EventProcessor(db, get_settings())
    result = processor.process(wire, _doc(
        "h-1",
        "Apple earnings beat expectations",
        "Apple launched the WonderPhone today as revenue growth surprised analysts.",
        T0,
    ))
    db.commit()
    mention = db.scalar(
        select(EventEntityMention).where(
            EventEntityMention.event_id == result.event.id,
            EventEntityMention.mention_type == "product",
        )
    )
    assert mention is not None
    aapl = db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))

    with pytest.raises(ValidationFailure):
        create_review_action(db, ReviewActionCreate(
            item_type="entity_mention", item_id=mention.id, decision="CORRECT",
            corrected_value={"resolution_state": "resolved"},
            reason="Trying to promote without a link", reviewer="tester",
        ))
    db.rollback()

    action = create_review_action(db, ReviewActionCreate(
        item_type="entity_mention", item_id=mention.id, decision="CORRECT",
        corrected_value={"resolution_state": "resolved", "resolved_instrument_id": aapl.id},
        reason="Confirmed product owner from the filing", reviewer="tester",
    ))
    db.expire_all()
    refreshed = db.get(EventEntityMention, mention.id)
    # Only the review status changed; extraction values are never rewritten.
    assert refreshed.review_status == "CORRECTED"
    assert refreshed.resolution_state == "unresolved"
    assert refreshed.resolved_instrument_id is None
    # The correction lives in the audit history alongside the original.
    assert action.original_value["resolution_state"] == "unresolved"
    assert action.corrected_value["resolved_instrument_id"] == aapl.id
    history = item_history(db, "entity_mention", mention.id)
    assert [h.id for h in history] == [action.id]

    # A second decision appends; history is never overwritten.
    second = create_review_action(db, ReviewActionCreate(
        item_type="entity_mention", item_id=mention.id, decision="CONFIRM",
        corrected_value={}, reason="Re-checked the filing text", reviewer="tester2",
    ))
    history = item_history(db, "entity_mention", mention.id)
    assert {h.id for h in history} == {action.id, second.id}
    db.expire_all()
    assert db.get(EventEntityMention, mention.id).review_status == "CONFIRMED"


def test_mention_queue_includes_only_ambiguous_or_low_confidence(seeded_db, client):
    db = seeded_db
    wire = _source(db, "wire-i")
    processor = EventProcessor(db, get_settings())
    processor.process(wire, _doc(
        "i-1",
        "SEBI update as Apple earnings beat expectations",
        "Apple launched the WonderPhone today in India as revenue growth surprised analysts.",
        T0,
    ))
    db.commit()
    response = client.get("/api/review/queue?item_type=entity_mention")
    assert response.status_code == 200, response.text
    items = response.json()
    texts = {item["current_value"]["mention_text"] for item in items}
    # Product pattern cue (0.5) is queued; high-confidence lexicon regulator is not.
    assert "WonderPhone" in texts
    assert "Securities and Exchange Board of India" not in texts
