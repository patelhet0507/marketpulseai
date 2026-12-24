"""FinBERT sentiment adapter (optional heavy dependency).

Requires requirements-ml.txt (transformers + torch) and ENABLE_TRANSFORMERS=true.
FinBERT is a sentiment classifier, not a direction predictor: its sentiment
distribution is mapped to directional scores and blended with a neutral prior.
Probabilities remain uncalibrated unless a calibration artifact is registered.
"""

from __future__ import annotations

import importlib.util

from app.ai.base import InferenceModel, ModelContext
from app.ai.baseline import BaselineHeuristicModel, _impact_category, _softmax
from app.core.config import get_settings
from app.schemas.predictions import AIPredictionOutput


class FinBertModel(InferenceModel):
    key = "finbert"
    display_name = "FinBERT financial sentiment"
    version = "1.0.0"
    kind = "finbert"
    requires = ("transformers", "torch")

    _pipeline = None

    def is_available(self) -> tuple[bool, str]:
        settings = get_settings()
        if not settings.enable_transformers:
            return False, "ENABLE_TRANSFORMERS is false"
        for module in self.requires:
            if importlib.util.find_spec(module) is None:
                return False, f"missing dependency: {module} (install requirements-ml.txt)"
        return True, "transformers + torch available"

    def _get_pipeline(self):
        if FinBertModel._pipeline is None:
            from transformers import pipeline

            settings = get_settings()
            FinBertModel._pipeline = pipeline(
                "text-classification",
                model=settings.finbert_model_name,
                top_k=None,
                truncation=True,
                max_length=512,
            )
        return FinBertModel._pipeline

    def predict(self, context: ModelContext) -> AIPredictionOutput:
        available, reason = self.is_available()
        if not available:
            from app.core.errors import ModelUnavailable

            raise ModelUnavailable(reason)

        scores = self._get_pipeline()(context.text()[:2000])[0]
        # FinBERT labels: positive / negative / neutral.
        by_label = {item["label"].lower(): float(item["score"]) for item in scores}
        positive = by_label.get("positive", 0.0)
        negative = by_label.get("negative", 0.0)
        neutral = by_label.get("neutral", 0.0)
        net = positive - negative

        horizon_decay = {1: 1.0, 3: 0.9, 5: 0.8}.get(context.horizon_days, 0.9)
        probs = _softmax(
            {
                "bullish": 1.6 * net * horizon_decay,
                "bearish": -1.6 * net * horizon_decay,
                "neutral": 0.3 + neutral,
            }
        ).normalized()
        best = probs.argmax_direction()
        max_prob = max(probs.bullish, probs.bearish, probs.neutral)
        direction = "uncertain" if max_prob < 0.45 else best

        baseline = BaselineHeuristicModel().predict(context)
        confidence = min(0.75, 0.30 + 0.35 * max_prob + 0.15 * context.event.evidence_quality)
        impact = _impact_category(
            0.55 * context.impact_prior + 0.25 * context.event.evidence_quality + 0.2 * max_prob
        )

        return AIPredictionOutput(
            event_category=context.event.category,
            ticker=context.instrument.ticker,
            exchange=context.instrument.exchange,
            company_name=context.instrument.company_name,
            sentiment=(
                "positive" if positive > max(negative, neutral)
                else "negative" if negative > max(positive, neutral)
                else "neutral"
            ),
            direction=direction,  # type: ignore[arg-type]
            impact_category=impact,  # type: ignore[arg-type]
            probabilities=probs,
            expected_abnormal_return=round(net * 0.015 * horizon_decay, 5),
            horizon_days=context.horizon_days,  # type: ignore[arg-type]
            model_confidence=round(confidence, 4),
            evidence_quality=context.event.evidence_quality,
            event_novelty=context.event.novelty,
            explanation=(
                f"FinBERT sentiment: positive={positive:.3f}, negative={negative:.3f}, "
                f"neutral={neutral:.3f}. Mapped to directional scores for "
                f"{context.instrument.ticker} over {context.horizon_days} trading day(s). "
                f"Sentiment is not impact; probabilities are uncalibrated. "
                f"Baseline cross-check suggests {baseline.direction}."
            ),
            source_urls=[context.event.url] if context.event.url and context.event.url.startswith("http") else [],
            risk_factors=["FinBERT sentiment may misread company-specific financial context"],
            missing_information=["No calibration artifact registered for this model"],
            model_name="finbert",
            model_version=self.version,
            is_calibrated=False,
        )
