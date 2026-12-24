"""Event story clustering: many source reports, one preserved timeline.

A cluster groups reports that the dedup layer judged to describe the same
underlying event (exact content hash or near-duplicate similarity inside the
comparison window). Membership never merges or deletes member events: every
report keeps its own source, timestamps (UTC + original), category and
sentiment, so updates, corrections and conflicting reports stay visible side
by side instead of overwriting the first version.

Relation labels describe how a later report relates to the anchor report:
- primary: the anchor/lead report (earliest clustered member)
- duplicate_coverage: same story retold, no new cue detected
- update: the text signals a development ("update", "now says", ...)
- correction: the text signals a correction ("correction", "clarifies", ...)
- conflicting: similar text but a different category or sentiment label

Labels come from transparent lexical cues + stored classifier labels. They
are grouping aids for reviewers, not verified facts about the reports.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.events import EventCluster, NewsEvent

RELATIONS = {"primary", "duplicate_coverage", "update", "correction", "conflicting"}

_CORRECTION_CUES = (
    "correction", "clarification", "clarifies", "amends", "amended", "retracts",
    "retraction", "wrongly reported", "earlier version", "in error",
)
_UPDATE_CUES = (
    "update:", "in an update", "latest update", "now says", "now said",
    "adds that", "further said", "developing story",
)


def relation_for(
    *,
    headline: str,
    summary: str | None,
    category: str,
    sentiment: str,
    anchor: NewsEvent | None,
    exact: bool = False,
) -> str:
    """Classify how a clustered report relates to its anchor report."""
    if anchor is None:
        return "primary"
    text = f"{headline} {summary or ''}".lower()
    if any(cue in text for cue in _CORRECTION_CUES):
        return "correction"
    if any(cue in text for cue in _UPDATE_CUES):
        return "update"
    if exact:
        return "duplicate_coverage"
    if anchor.event_category != category or anchor.sentiment != sentiment:
        return "conflicting"
    return "duplicate_coverage"


def _recompute(db: Session, cluster: EventCluster) -> None:
    members = db.scalars(
        select(NewsEvent)
        .where(NewsEvent.cluster_id == cluster.id)
        .order_by(NewsEvent.published_at.asc())
    ).all()
    if not members:
        return
    canonical = members[0]
    cluster.canonical_event_id = canonical.id
    cluster.title = canonical.headline
    cluster.event_category = canonical.event_category
    cluster.first_published_at = canonical.published_at
    cluster.last_published_at = members[-1].published_at
    cluster.member_count = len(members)
    cluster.source_count = len({m.source_id for m in members})


def assign_cluster(
    db: Session,
    event: NewsEvent,
    *,
    anchor: NewsEvent | None = None,
    relation: str = "primary",
    similarity: float | None = None,
) -> EventCluster:
    """Attach ``event`` to its anchor's cluster (or start a new cluster).

    Flushes but does not commit; the caller owns the transaction.
    """
    if relation not in RELATIONS:
        raise ValueError(f"unknown cluster relation {relation!r}")
    if anchor is None:
        cluster = EventCluster(
            canonical_event_id=event.id,
            title=event.headline,
            event_category=event.event_category,
            first_published_at=event.published_at,
            last_published_at=event.published_at,
            source_count=1,
            member_count=1,
            status="active",
            meta={},
        )
        db.add(cluster)
        db.flush()
        event.cluster_id = cluster.id
        event.cluster_relation = "primary"
    else:
        if anchor.cluster_id is None:
            cluster = EventCluster(
                canonical_event_id=anchor.id,
                title=anchor.headline,
                event_category=anchor.event_category,
                first_published_at=anchor.published_at,
                last_published_at=anchor.published_at,
                source_count=1,
                member_count=1,
                status="active",
                meta={},
            )
            db.add(cluster)
            db.flush()
            anchor.cluster_id = cluster.id
            anchor.cluster_relation = "primary"
        else:
            cluster = db.get(EventCluster, anchor.cluster_id)
            if cluster is None:  # dangling FK guard; start a fresh cluster
                cluster = EventCluster(
                    canonical_event_id=anchor.id,
                    title=anchor.headline,
                    event_category=anchor.event_category,
                    first_published_at=anchor.published_at,
                    last_published_at=anchor.published_at,
                    source_count=1,
                    member_count=1,
                    status="active",
                    meta={},
                )
                db.add(cluster)
                db.flush()
                anchor.cluster_id = cluster.id
                anchor.cluster_relation = "primary"
        event.cluster_id = cluster.id
        event.cluster_relation = relation
    if similarity is not None:
        event.meta = {**(event.meta or {}), "cluster_similarity": round(float(similarity), 4)}
    event.dedup_group = event.cluster_id
    db.flush()
    _recompute(db, cluster)
    db.flush()
    return cluster


def cluster_members(db: Session, cluster_id: str) -> list[NewsEvent]:
    """Member events in publication order (the story timeline)."""
    return list(
        db.scalars(
            select(NewsEvent)
            .where(NewsEvent.cluster_id == cluster_id)
            .order_by(NewsEvent.published_at.asc(), NewsEvent.first_seen_at.asc())
        ).all()
    )


def cluster_for_event(db: Session, event: NewsEvent) -> tuple[EventCluster | None, list[NewsEvent]]:
    if event.cluster_id is None:
        return None, [event]
    cluster = db.get(EventCluster, event.cluster_id)
    if cluster is None:
        return None, [event]
    return cluster, cluster_members(db, cluster.id)


def cluster_counts(db: Session) -> dict[str, int]:
    total = db.scalar(select(func.count()).select_from(EventCluster)) or 0
    multi = db.scalar(
        select(func.count()).select_from(EventCluster).where(EventCluster.member_count > 1)
    ) or 0
    return {"clusters": int(total), "multi_report_clusters": int(multi)}
