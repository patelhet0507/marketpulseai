from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models.events import NewsEvent, RawDocument
from app.services.dedup import content_hash, find_near_duplicate, jaccard, shingles


def _event(db, source_id, headline, summary, published):
    raw = RawDocument(
        source_id=source_id,
        external_id=headline[:40],
        title=headline,
        summary=summary,
        published_at=published,
        first_seen_at=published,
        content_hash=content_hash(headline),
        raw_payload={},
        status="processed",
    )
    db.add(raw)
    db.flush()
    event = NewsEvent(
        raw_document_id=raw.id,
        source_id=source_id,
        headline=headline,
        summary=summary,
        published_at=published,
        first_seen_at=published,
        content_hash=content_hash(headline),
        event_category="other",
    )
    db.add(event)
    db.flush()
    return event


def test_content_hash_is_stable_and_normalized():
    a = content_hash("Apple beats estimates", "https://x.com/1")
    b = content_hash("  apple   BEATS estimates", "https://x.com/1")
    assert a == b
    assert a != content_hash("Apple misses estimates", "https://x.com/1")


def test_shingles_and_jaccard():
    a = shingles("nvidia shares jump after earnings beat")
    b = shingles("nvidia shares jump after earnings beat strong")
    assert jaccard(a, b) > 0.7
    assert jaccard(a, shingles("nvidia shares jump after earnings beat")) == 1.0
    assert jaccard(a, shingles("completely different topic about banks")) == 0.0


def test_near_duplicate_detection(seeded_db):
    db = seeded_db
    from sqlalchemy import select
    from app.models.sources import Source

    source = db.scalar(select(Source).limit(1))
    published = datetime.now(timezone.utc) - timedelta(hours=2)
    original = _event(
        db,
        source.id,
        "Reliance Industries beats quarterly profit estimates",
        "Strong refining margins drove the beat according to the company filing.",
        published,
    )
    db.commit()

    duplicate, score = find_near_duplicate(
        db,
        "Reliance Industries beats quarterly profit estimates",
        "Strong refining margins drove the beat according to the company filing",
        published + timedelta(minutes=30),
    )
    assert duplicate is not None and duplicate.id == original.id
    assert score >= 0.72

    not_duplicate, low_score = find_near_duplicate(
        db,
        "Banking sector faces new capital rules",
        "The regulator proposed higher risk weights for unsecured loans.",
        published + timedelta(hours=1),
    )
    assert not_duplicate is None
    assert low_score < 0.72
