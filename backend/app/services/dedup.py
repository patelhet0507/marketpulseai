"""Content-hash and near-duplicate detection.

Exact duplicates use a SHA-256 content hash. Near duplicates use Jaccard
similarity over word shingles against recent events, which catches syndicated
rewrites while keeping the comparison cheap.
"""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.events import NewsEvent

_WORD = re.compile(r"[a-z0-9]+")
_NEAR_DUP_THRESHOLD = 0.72
_COMPARISON_WINDOW_HOURS = 72
_MAX_COMPARISONS = 500


def normalize_for_hash(text: str) -> str:
    return " ".join(_WORD.findall((text or "").lower()))


def content_hash(*parts: str) -> str:
    basis = "|".join(normalize_for_hash(p) for p in parts)
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def shingles(text: str, k: int = 3) -> set[str]:
    words = _WORD.findall((text or "").lower())
    if len(words) < k:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i: i + k]) for i in range(len(words) - k + 1)}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    intersection = len(a & b)
    union = len(a | b)
    return intersection / union if union else 0.0


def find_near_duplicate(
    db: Session,
    headline: str,
    summary: str | None,
    published_at,
    *,
    threshold: float = _NEAR_DUP_THRESHOLD,
) -> tuple[NewsEvent | None, float]:
    """Compare against recent events in a bounded window."""
    window_start = published_at - timedelta(hours=_COMPARISON_WINDOW_HOURS)
    window_end = published_at + timedelta(hours=6)
    rows = db.scalars(
        select(NewsEvent)
        .where(NewsEvent.published_at >= window_start, NewsEvent.published_at <= window_end)
        .order_by(NewsEvent.published_at.desc())
        .limit(_MAX_COMPARISONS)
    ).all()
    candidate = shingles(f"{headline} {summary or ''}")
    best: NewsEvent | None = None
    best_score = 0.0
    for row in rows:
        score = jaccard(candidate, shingles(f"{row.headline} {row.summary or ''}"))
        if score > best_score:
            best, best_score = row, score
    if best is not None and best_score >= threshold:
        return best, round(best_score, 4)
    return None, round(best_score, 4)


def novelty_score(db: Session, headline: str, summary: str | None) -> float:
    """1 - best similarity among recent events (0.7 when nothing comparable)."""
    candidate = shingles(f"{headline} {summary or ''}")
    window_start = utcnow() - timedelta(days=7)
    rows = db.scalars(
        select(NewsEvent)
        .where(NewsEvent.published_at >= window_start)
        .order_by(NewsEvent.published_at.desc())
        .limit(_MAX_COMPARISONS)
    ).all()
    if not rows:
        return 0.7
    best = max(jaccard(candidate, shingles(f"{r.headline} {r.summary or ''}")) for r in rows)
    return round(max(0.0, min(1.0, 1.0 - best)), 4)
