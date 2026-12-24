"""Hybrid ensemble that averages available model distributions.

Members are interchangeable adapters. A member that is unavailable (missing
weights/dependencies) is skipped with a recorded reason rather than failing the
whole ensemble. Probabilities are averaged; calibration is only claimed when
every contributing member is calibrated AND a calibration artifact is
registered (never by default).
"""

from __future__ import annotations

from app.ai.base import InferenceModel, ModelContext
from app.schemas.predictions import AIPredictionOutput, DirectionalProbabilities


class EnsembleModel(InferenceModel):
    key = "ensemble"
    display_name = "Hybrid ensemble"
    version = "1.0.0"
    kind = "ensemble"
    requires: tuple[str, ...] = ()

    def __init__(self, members: list[InferenceModel] | None = None):
        if members is None:
            from app.ai.registry import build_ensemble_members

            members = build_ensemble_members()
        self.members = members

    def is_available(self) -> tuple[bool, str]:
        usable = [m for m in self.members if m.is_available()[0]]
        if not usable:
            return False, "no ensemble members available"
        return True, f"{len(usable)} member(s) available: {', '.join(m.key for m in usable)}"

    def predict(self, context: ModelContext) -> AIPredictionOutput:
        outputs: list[AIPredictionOutput] = []
        skipped: list[str] = []
        for member in self.members:
            available, reason = member.is_available()
            if not available:
                skipped.append(f"{member.key}: {reason}")
                continue
            try:
                outputs.append(member.predict(context))
            except Exception as exc:  # member failures must not kill the ensemble
                skipped.append(f"{member.key}: {exc}")

        if not outputs:
            from app.core.errors import ModelUnavailable

            raise ModelUnavailable("No ensemble member could produce a prediction")

        bullish = sum(o.probabilities.bullish for o in outputs) / len(outputs)
        bearish = sum(o.probabilities.bearish for o in outputs) / len(outputs)
        neutral = sum(o.probabilities.neutral for o in outputs) / len(outputs)
        probs = DirectionalProbabilities(
            bullish=round(bullish, 6), bearish=round(bearish, 6), neutral=round(neutral, 6)
        ).normalized()

        best = probs.argmax_direction()
        max_prob = max(probs.bullish, probs.bearish, probs.neutral)
        direction = "uncertain" if max_prob < 0.45 else best
        agreement = sum(1 for o in outputs if o.direction == best) / len(outputs)
        confidence = round(min(0.8, max_prob * (0.7 + 0.3 * agreement)), 4)

        expected_returns = [o.expected_abnormal_return for o in outputs if o.expected_abnormal_return is not None]
        expected_return = round(sum(expected_returns) / len(expected_returns), 5) if expected_returns else None
        impacts = [o.impact_category for o in outputs]
        impact = max(impacts, key=lambda i: ["low", "medium", "high", "critical"].index(i))

        return AIPredictionOutput(
            event_category=context.event.category,
            ticker=context.instrument.ticker,
            exchange=context.instrument.exchange,
            company_name=context.instrument.company_name,
            sentiment=outputs[0].sentiment,
            direction=direction,  # type: ignore[arg-type]
            impact_category=impact,  # type: ignore[arg-type]
            probabilities=probs,
            expected_abnormal_return=expected_return,
            horizon_days=context.horizon_days,  # type: ignore[arg-type]
            model_confidence=confidence,
            evidence_quality=context.event.evidence_quality,
            event_novelty=context.event.novelty,
            explanation=(
                f"Ensemble of {len(outputs)} model(s): {', '.join(o.model_name for o in outputs)}. "
                f"Member agreement on '{best}' = {agreement:.0%}. Probabilities are averaged "
                f"and remain uncalibrated unless a calibration artifact is registered."
            ),
            source_urls=[context.event.url] if context.event.url and context.event.url.startswith("http") else [],
            risk_factors=["Ensemble members may share the same underlying biases"],
            missing_information=[f"Skipped members: {'; '.join(skipped)}"] if skipped else [],
            model_name="hybrid-ensemble",
            model_version=self.version,
            is_calibrated=False,
        )
