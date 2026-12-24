"""Deterministic rule-based baseline.

Purpose: an always-available, fully transparent reference model. It combines
lexicon sentiment with the event-category prior and evidence quality.

IMPORTANT: its probabilities are NOT calibrated. They are normalized scores,
recorded with is_calibrated=False, and must not be presented as statistically
validated probabilities.
"""

from __future__ import annotations

import math

from app.ai.base import InferenceModel, ModelContext
from app.schemas.predictions import AIPredictionOutput, DirectionalProbabilities
from app.services.taxonomy import CATEGORY_BY_KEY


def _softmax(scores: dict[str, float]) -> DirectionalProbabilities:
    max_score = max(scores.values())
    exps = {k: math.exp(v - max_score) for k, v in scores.items()}
    total = sum(exps.values())
    probs = {k: v / total for k, v in exps.items()}
    return DirectionalProbabilities(
        bullish=round(probs["bullish"], 6),
        bearish=round(probs["bearish"], 6),
        neutral=round(1 - round(probs["bullish"], 6) - round(probs["bearish"], 6), 6),
    )


def _impact_category(score: float) -> str:
    if score >= 0.82:
        return "critical"
    if score >= 0.65:
        return "high"
    if score >= 0.45:
        return "medium"
    return "low"


class BaselineHeuristicModel(InferenceModel):
    key = "baseline"
    display_name = "Baseline heuristic (lexicon + category prior)"
    version = "1.0.0"
    kind = "baseline"
    requires: tuple[str, ...] = ()

    def is_available(self) -> tuple[bool, str]:
        return True, "always available (no heavy dependencies)"

    def predict(self, context: ModelContext) -> AIPredictionOutput:
        spec = CATEGORY_BY_KEY.get(context.event.category)
        category_prior = spec.direction_prior if spec else 0.0
        category_label = spec.label if spec else context.event.category

        sentiment = max(-1.0, min(1.0, context.event.sentiment_score))
        combined = 0.55 * sentiment + 0.45 * category_prior
        combined = max(-1.0, min(1.0, combined))
        horizon_decay = {1: 1.0, 3: 0.9, 5: 0.8}.get(context.horizon_days, 0.9)

        neutral_boost = 0.55 if abs(combined) < 0.08 else 0.25
        probs = _softmax(
            {
                "bullish": 1.9 * combined * horizon_decay,
                "bearish": -1.9 * combined * horizon_decay,
                "neutral": neutral_boost,
            }
        ).normalized()

        best_direction = probs.argmax_direction()
        max_prob = max(probs.bullish, probs.bearish, probs.neutral)
        direction = "uncertain" if max_prob < 0.42 else best_direction

        impact_score = (
            0.55 * context.impact_prior
            + 0.25 * context.event.evidence_quality
            + 0.20 * context.event.novelty
        )
        impact = _impact_category(impact_score)

        expected_return = None
        if abs(combined) > 0.02:
            expected_return = round(combined * 0.02 * horizon_decay, 5)

        confidence = max(
            0.05,
            min(
                0.80,
                0.30
                + 0.30 * abs(combined)
                + 0.20 * context.event.evidence_quality
                - 0.10 * (1 - context.event.novelty),
            ),
        )

        risk_factors: list[str] = []
        if context.event.evidence_quality < 0.55:
            risk_factors.append("Low evidence quality: single or unverified source")
        if context.event.novelty < 0.3:
            risk_factors.append("Event closely resembles recent news; reaction may already be priced")
        if context.event.category in {"interest_rate_change", "inflation", "geopolitical", "macro_release"}:
            risk_factors.append("Macro event may move the whole market rather than this company specifically")
        if not context.event.summary:
            risk_factors.append("No summary available; classification relies on the headline")
        if impact in {"high", "critical"} and context.event.evidence_quality < 0.7:
            risk_factors.append("High predicted impact with limited corroboration")

        missing: list[str] = [
            "No fundamentals, valuation or market-cap context",
            "No intraday price reaction available at prediction time",
            "Probabilities are uncalibrated normalized scores",
        ]
        if not context.market_features:
            missing.append("No historical price features for this instrument")

        source_urls = [context.event.url] if context.event.url and context.event.url.startswith("http") else []
        direction_text = {
            "bullish": "potentially bullish",
            "bearish": "potentially bearish",
            "neutral": "likely neutral",
            "uncertain": "directionally uncertain",
        }[direction]
        explanation = (
            f"Rule-based baseline: category '{category_label}' (prior {category_prior:+.2f}), "
            f"lexicon sentiment {sentiment:+.2f}, evidence quality "
            f"{context.event.evidence_quality:.2f} (source reliability "
            f"{context.event.source_reliability}), novelty {context.event.novelty:.2f}. "
            f"For {context.instrument.company_name} ({context.instrument.ticker}, "
            f"{context.instrument.exchange}) over {context.horizon_days} trading day(s) "
            f"the event is {direction_text}. This is an uncalibrated heuristic, not a "
            f"validated market forecast."
        )

        return AIPredictionOutput(
            event_category=context.event.category,
            ticker=context.instrument.ticker,
            exchange=context.instrument.exchange,
            company_name=context.instrument.company_name,
            sentiment=context.event.sentiment_label,  # type: ignore[arg-type]
            direction=direction,  # type: ignore[arg-type]
            impact_category=impact,  # type: ignore[arg-type]
            probabilities=probs,
            expected_abnormal_return=expected_return,
            horizon_days=context.horizon_days,  # type: ignore[arg-type]
            model_confidence=round(confidence, 4),
            evidence_quality=context.event.evidence_quality,
            event_novelty=context.event.novelty,
            explanation=explanation,
            source_urls=source_urls,
            risk_factors=risk_factors,
            missing_information=missing,
            model_name="baseline-heuristic",
            model_version=self.version,
            is_calibrated=False,
        )
