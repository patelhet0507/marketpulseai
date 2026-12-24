"""Raw documents, normalized news events, entities and relationships."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin


class RawDocument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable record of what a provider returned.

    Only permitted metadata and short summaries are stored - never the full
    text of copyrighted articles.
    """

    __tablename__ = "raw_documents"
    __table_args__ = (
        UniqueConstraint("source_id", "external_id", name="uq_raw_document_external"),
        Index("ix_raw_documents_published", "published_at"),
    )

    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(255))
    url: Mapped[str | None] = mapped_column(String(1024))
    title: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at_original: Mapped[str | None] = mapped_column(String(64))
    original_timezone: Mapped[str | None] = mapped_column(String(64))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="new")  # new|processed|duplicate|rejected|error
    error: Mapped[str | None] = mapped_column(Text)

    event: Mapped["NewsEvent | None"] = relationship(back_populates="raw_document", uselist=False)


class NewsEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "news_events"
    __table_args__ = (
        Index("ix_news_events_published", "published_at"),
        Index("ix_news_events_hash", "content_hash"),
        Index("ix_news_events_status", "status"),
    )

    raw_document_id: Mapped[str] = mapped_column(
        ForeignKey("raw_documents.id"), unique=True, nullable=False
    )
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False, index=True)
    headline: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(1024))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at_original: Mapped[str | None] = mapped_column(String(64))
    original_timezone: Mapped[str | None] = mapped_column(String(64))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    dedup_group: Mapped[str] = mapped_column(String(64), default="")
    # Story clustering: every report about the same underlying event keeps its
    # own row/source/timestamps and points at one EventCluster. NULL = legacy
    # row created before clustering existed (never silently backfilled).
    cluster_id: Mapped[str | None] = mapped_column(
        ForeignKey("event_clusters.id"), index=True
    )
    # primary|duplicate_coverage|update|correction|conflicting
    cluster_relation: Mapped[str | None] = mapped_column(String(24))
    event_category: Mapped[str] = mapped_column(String(64), default="other", index=True)
    country: Mapped[str | None] = mapped_column(String(2))
    industries: Mapped[list[str]] = mapped_column(JSONType, default=list)
    sentiment: Mapped[str] = mapped_column(String(16), default="neutral")
    novelty_score: Mapped[float] = mapped_column(Float, default=0.5)
    evidence_quality: Mapped[float] = mapped_column(Float, default=0.5)
    status: Mapped[str] = mapped_column(String(24), default="processed")
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)

    raw_document: Mapped[RawDocument] = relationship(back_populates="event")
    entities: Mapped[list["EventEntity"]] = relationship(back_populates="event")


class EventCluster(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One underlying story grouped from many source reports.

    Membership is stored on ``NewsEvent.cluster_id``; this row only carries
    derived aggregates (earliest report is canonical). Aggregates are
    recomputed by the clustering service whenever a member joins - the member
    events themselves are never merged or deleted.
    """

    __tablename__ = "event_clusters"

    # use_alter: news_events.cluster_id already points back here (known cycle).
    canonical_event_id: Mapped[str | None] = mapped_column(
        ForeignKey("news_events.id", use_alter=True, name="fk_event_clusters_canonical_event_id_news_events")
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    event_category: Mapped[str] = mapped_column(String(64), default="other")
    first_published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_count: Mapped[int] = mapped_column(Integer, default=1)
    member_count: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(24), default="active")  # active|closed
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)


class EventEntityMention(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Non-instrument mentions (executives, regulators, sectors, countries...).

    A mention is text evidence, not a resolved entity: ``resolution_state``
    stays ``unresolved`` unless a reviewer records a resolution in the
    append-only review history. Original mention rows are never rewritten by
    review actions (only ``review_status`` changes, as with mappings).
    """

    __tablename__ = "event_entity_mentions"
    __table_args__ = (Index("ix_event_entity_mentions_event", "event_id"),)

    event_id: Mapped[str] = mapped_column(ForeignKey("news_events.id"), nullable=False, index=True)
    mention_text: Mapped[str] = mapped_column(String(255), nullable=False)
    # executive|government_body|regulator|product|sector|country|organization
    mention_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    resolved_instrument_id: Mapped[str | None] = mapped_column(ForeignKey("instruments.id"))
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    # resolved|ambiguous|unresolved - extraction-time lexical state
    resolution_state: Mapped[str] = mapped_column(String(16), default="unresolved", index=True)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    review_status: Mapped[str] = mapped_column(String(16), default="AUTO", index=True)


class EventEntity(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "event_entities"
    __table_args__ = (UniqueConstraint("event_id", "instrument_id", name="uq_event_entity"),)

    event_id: Mapped[str] = mapped_column(ForeignKey("news_events.id"), nullable=False, index=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(32), default="mentioned")  # subject|mentioned|competitor|supplier|subsidiary
    relevance: Mapped[float] = mapped_column(Float, default=0.3)
    sentiment: Mapped[str] = mapped_column(String(16), default="neutral")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    # DIRECT|INDIRECT|SECTOR_LEVEL|MARKET_WIDE|UNVERIFIED
    mapping_class: Mapped[str] = mapped_column(String(16), default="UNVERIFIED", index=True)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    review_status: Mapped[str] = mapped_column(String(16), default="AUTO", index=True)  # AUTO|NEEDS_REVIEW|CONFIRMED|CORRECTED|REJECTED

    event: Mapped[NewsEvent] = relationship(back_populates="entities")


class EventRelationship(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "event_relationships"

    event_id: Mapped[str] = mapped_column(ForeignKey("news_events.id"), nullable=False, index=True)
    from_entity_id: Mapped[str] = mapped_column(ForeignKey("event_entities.id"), nullable=False)
    to_entity_id: Mapped[str] = mapped_column(ForeignKey("event_entities.id"), nullable=False)
    relationship_type: Mapped[str] = mapped_column(String(32), default="co_mentioned")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    evidence: Mapped[str | None] = mapped_column(Text)
