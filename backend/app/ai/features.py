"""Stable numeric feature vector shared by tree-based models.

Feature order is versioned: changing it requires a new model version, because
serialized boosters depend on positional inputs.
"""

from __future__ import annotations

import hashlib
import math

from app.ai.base import ModelContext

CATEGORY_BUCKETS = 8
RELIABILITY_VALUE = {"A": 1.0, "B": 0.75, "C": 0.5, "D": 0.25}

FEATURE_NAMES: list[str] = [
    "sentiment_score",
    "novelty",
    "evidence_quality",
    "impact_prior",
    "horizon_days",
    "log_text_length",
    "has_summary",
    "reliability",
    "category_bucket_0",
    "category_bucket_1",
    "category_bucket_2",
    "category_bucket_3",
    "category_bucket_4",
    "category_bucket_5",
    "category_bucket_6",
    "category_bucket_7",
]


def category_bucket(category: str) -> int:
    digest = hashlib.md5(category.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % CATEGORY_BUCKETS


def feature_dict(context: ModelContext) -> dict[str, float]:
    bucket = category_bucket(context.event.category)
    text_length = len(context.text())
    values: dict[str, float] = {
        "sentiment_score": context.event.sentiment_score,
        "novelty": context.event.novelty,
        "evidence_quality": context.event.evidence_quality,
        "impact_prior": context.impact_prior,
        "horizon_days": float(context.horizon_days),
        "log_text_length": math.log1p(text_length),
        "has_summary": 1.0 if context.event.summary else 0.0,
        "reliability": RELIABILITY_VALUE.get(context.event.source_reliability, 0.5),
    }
    for idx in range(CATEGORY_BUCKETS):
        values[f"category_bucket_{idx}"] = 1.0 if bucket == idx else 0.0
    return values


def build_feature_vector(context: ModelContext) -> list[float]:
    values = feature_dict(context)
    return [float(values[name]) for name in FEATURE_NAMES]
