"""Event processing engine.

Pipeline for every incoming document:
validate source/document -> normalize UTC while preserving the original
timestamp -> first-seen -> content hash -> exact/near duplicate detection ->
headline/summary -> company detection -> industry/country -> classification ->
novelty -> persist event + entity graph. Eligible events are then handed to the
AI prediction pipeline by the ingestion service.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.base import NormalizedDocument, ensure_utc, validate_http_url
from app.core.config import Settings
from app.db.base import utcnow
from app.models.events import EventEntity, EventEntityMention, EventRelationship, NewsEvent, RawDocument
from app.models.sources import Source
from app.services.clustering import assign_cluster, relation_for
from app.services.dedup import find_near_duplicate, novelty_score
from app.services.entities import build_universe, extract_entities, extract_mentions
from app.services.sentiment import score_text
from app.services.taxonomy import CATEGORY_BY_KEY, classify_text

RELIABILITY_EVIDENCE = {"A": 0.90, "B": 0.75, "C": 0.50, "D": 0.30}


@dataclass
class ProcessingResult:
    status: str  # created | duplicate | rejected
    event: NewsEvent | None = None
    raw_document: RawDocument | None = None
    reason: str | None = None
    duplicate_of: str | None = None


class EventProcessor:
    def __init__(self, db: Session, settings: Settings):
        self.db = db
        self.settings = settings

    def _evidence_quality(self, source: Source, doc: NormalizedDocument) -> float:
        base = RELIABILITY_EVIDENCE.get(source.reliability_level, 0.5)
        if doc.url:
            base += 0.03
        if doc.summary:
            base += 0.02
        if not doc.published_at_original:
            base -= 0.08  # timestamp synthesized from first-seen
        return round(max(0.0, min(0.97, base)), 4)

    def process(self, source: Source, doc: NormalizedDocument) -> ProcessingResult:
        if not source.enabled:
            return ProcessingResult(status="rejected", reason="source disabled")

        published_at = ensure_utc(doc.published_at)
        first_seen = utcnow()
        digest = doc.content_hash

        # Re-ingesting the same provider item is a no-op.
        if doc.external_id:
            existing_raw = self.db.scalar(
                select(RawDocument).where(
                    RawDocument.source_id == source.id,
                    RawDocument.external_id == doc.external_id,
                )
            )
            if existing_raw is not None:
                return ProcessingResult(
                    status="duplicate",
                    raw_document=existing_raw,
                    reason="provider item already ingested",
                    duplicate_of=existing_raw.id,
                )

        # Exact duplicate by content hash.
        exact = self.db.scalar(select(NewsEvent).where(NewsEvent.content_hash == digest))
        raw = RawDocument(
            source_id=source.id,
            external_id=doc.external_id,
            url=validate_http_url(doc.url),
            title=doc.title,
            summary=doc.summary,
            published_at=published_at,
            published_at_original=doc.published_at_original,
            original_timezone=doc.original_timezone,
            first_seen_at=first_seen,
            content_hash=digest,
            raw_payload=doc.payload,
            status="new",
            error=None,
        )
        self.db.add(raw)
        self.db.flush()

        # Cluster anchoring: duplicate coverage is preserved as its own event
        # in the anchor's story cluster (source + original timestamps intact)
        # instead of being dropped. The ProcessingResult still reports
        # "duplicate" so ingestion counts it as a duplicate and never runs
        # predictions/notifications for the clustered copy.
        anchor = exact
        similarity = 1.0 if exact is not None else 0.0
        if anchor is None:
            near, similarity = find_near_duplicate(self.db, doc.title, doc.summary, published_at)
            anchor = near

        # Classify and enrich.
        text = f"{doc.title}. {doc.summary or ''}"
        classification = classify_text(text, headline=doc.title)
        spec = CATEGORY_BY_KEY.get(classification.category)
        sentiment = score_text(text)
        novelty = novelty_score(self.db, doc.title, doc.summary)
        evidence = self._evidence_quality(source, doc)

        event = NewsEvent(
            raw_document_id=raw.id,
            source_id=source.id,
            headline=doc.title,
            summary=doc.summary,
            url=validate_http_url(doc.url),
            published_at=published_at,
            published_at_original=doc.published_at_original,
            original_timezone=doc.original_timezone,
            first_seen_at=first_seen,
            content_hash=digest,
            dedup_group=digest[:16],
            event_category=classification.category,
            country=source.country,
            industries=[],
            sentiment=sentiment["label"],
            novelty_score=novelty,
            evidence_quality=evidence,
            status="processed",
            is_synthetic=doc.is_synthetic,
            meta={
                "classification_scores": classification.scores,
                "matched_keywords": classification.matched_keywords,
                "sentiment_score": sentiment["score"],
                "sentiment_terms": {
                    "positive": sentiment["positives"],
                    "negative": sentiment["negatives"],
                },
                "impact_prior": spec.impact_prior if spec else 0.3,
                "provider_payload": doc.payload,
            },
        )
        self.db.add(event)
        self.db.flush()
        raw.status = "processed"

        # Entity linking: a mention is stored with role/relevance, not treated
        # as automatic impact.
        universe = build_universe(self.db)
        matches = extract_entities(
            text,
            universe,
            headline=doc.title,
            sentiment=sentiment["label"],
            limit=10,
            source_reliability=source.reliability_level,
            event_category=event.event_category,
            sector_hint=spec.industry if spec else None,
        )
        entity_rows: list[EventEntity] = []
        for match in matches:
            review_status = (
                "NEEDS_REVIEW"
                if match.mapping_class == "UNVERIFIED" or match.confidence < 0.55
                else "AUTO"
            )
            row = EventEntity(
                event_id=event.id,
                instrument_id=match.instrument_id,
                role=match.role,
                relevance=match.relevance,
                sentiment=match.sentiment,
                confidence=match.confidence,
                mapping_class=match.mapping_class,
                evidence=match.evidence,
                review_status=review_status,
            )
            self.db.add(row)
            entity_rows.append(row)
        self.db.flush()

        # Relationship graph: event co-mentions, role edges, and explicit
        # parent/subsidiary edges (they are never merged into one entity).
        parent_by_instrument = {ref.id: ref.parent_instrument_id for ref in universe}
        by_instrument = {match.instrument_id: row for match, row in zip(matches, entity_rows)}
        relations: list[tuple[str, str, str, float, str]] = []
        if len(entity_rows) > 1:
            subject = entity_rows[0]
            for other in entity_rows[1:5]:
                if other.role == "competitor":
                    relations.append(
                        (subject.id, other.id, "competitor_of",
                         round(min(subject.confidence, other.confidence) * 0.8, 4),
                         "competitor cue in text")
                    )
                elif other.role == "supplier":
                    # "A is supplier of B" -> A supplier_of B
                    relations.append(
                        (other.id, subject.id, "supplier_of",
                         round(min(subject.confidence, other.confidence) * 0.8, 4),
                         "supplier cue in text")
                    )
                else:
                    relations.append(
                        (subject.id, other.id, "co_mentioned",
                         round(min(subject.confidence, other.confidence) * 0.7, 4),
                         f"roles: {subject.role} -> {other.role}")
                    )
        for match, row in zip(matches, entity_rows):
            parent_id = parent_by_instrument.get(match.instrument_id)
            if parent_id and parent_id in by_instrument and parent_id != match.instrument_id:
                parent_row = by_instrument[parent_id]
                relations.append(
                    (
                        row.id,
                        parent_row.id,
                        "subsidiary_of",
                        round(min(row.confidence, parent_row.confidence), 4),
                        "instrument parent relationship; entities remain distinct",
                    )
                )
        seen_relations: set[tuple[str, str, str]] = set()
        for from_id, to_id, rel_type, confidence, evidence_text in relations:
            key = (from_id, to_id, rel_type)
            if key in seen_relations:
                continue
            seen_relations.add(key)
            self.db.add(
                EventRelationship(
                    event_id=event.id,
                    from_entity_id=from_id,
                    to_entity_id=to_id,
                    relationship_type=rel_type,
                    confidence=confidence,
                    evidence=evidence_text,
                )
            )

        # Industries from category + matched company sectors.
        sectors: list[str] = []
        if spec and spec.industry:
            sectors.append(spec.industry)
        for ref in universe:
            if any(m.instrument_id == ref.id for m in matches) and ref.sector:
                if ref.sector not in sectors:
                    sectors.append(ref.sector)
        event.industries = sectors[:6]

        # Story clustering + non-instrument mentions. Both are additive
        # records: cluster assignment never rewrites the anchor's content and
        # mentions stay explicitly unresolved text evidence.
        relation = relation_for(
            headline=doc.title,
            summary=doc.summary,
            category=event.event_category,
            sentiment=sentiment["label"],
            anchor=anchor,
            exact=anchor is not None and similarity >= 1.0,
        )
        assign_cluster(
            self.db,
            event,
            anchor=anchor,
            relation=relation,
            similarity=similarity if anchor is not None else None,
        )
        if anchor is not None:
            raw.status = "duplicate"
            raw.error = (
                f"clustered as {relation} of event {anchor.id} "
                f"(similarity={similarity:.2f}); report preserved in cluster timeline"
            )
        for mention in extract_mentions(text, universe):
            self.db.add(
                EventEntityMention(
                    event_id=event.id,
                    mention_text=mention.mention_text,
                    mention_type=mention.mention_type,
                    resolved_instrument_id=mention.resolved_instrument_id,
                    confidence=mention.confidence,
                    resolution_state=mention.resolution_state,
                    evidence=mention.evidence,
                    review_status=(
                        "NEEDS_REVIEW"
                        if mention.resolution_state != "resolved" or mention.confidence < 0.6
                        else "AUTO"
                    ),
                )
            )

        self.db.flush()
        if anchor is not None:
            return ProcessingResult(
                status="duplicate",
                event=event,
                raw_document=raw,
                reason=f"clustered duplicate coverage ({relation}, similarity={similarity:.2f})",
                duplicate_of=anchor.id,
            )
        return ProcessingResult(status="created", event=event, raw_document=raw)
