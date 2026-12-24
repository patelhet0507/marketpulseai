"""DeBERTa-v3 event-classification adapter (optional, needs a fine-tuned artifact).

The adapter classifies the *event category* with a fine-tuned sequence
classifier and delegates directional scoring to the transparent baseline
probability mapping, adjusted by the predicted category's prior. That split is
stated in the explanation - DeBERTa does not output calibrated direction
probabilities by itself.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

from app.ai.base import InferenceModel, ModelContext
from app.ai.baseline import BaselineHeuristicModel
from app.schemas.predictions import AIPredictionOutput
from app.services.taxonomy import CATEGORY_BY_KEY, CATEGORY_KEYS


class DebertaModel(InferenceModel):
    key = "deberta"
    display_name = "DeBERTa-v3 event classifier (fine-tuned)"
    version = "1.0.0"
    kind = "deberta"
    requires = ("transformers", "torch")

    _pipeline = None

    def artifact_path(self) -> str | None:
        return os.environ.get("DEBERTA_MODEL_PATH") or None

    def is_available(self) -> tuple[bool, str]:
        for module in self.requires:
            if importlib.util.find_spec(module) is None:
                return False, f"missing dependency: {module} (install requirements-ml.txt)"
        path = self.artifact_path()
        if not path:
            return False, "DEBERTA_MODEL_PATH is not set (fine-tuned artifact required)"
        if not Path(path).exists():
            return False, f"DeBERTa artifact not found: {path}"
        return True, "fine-tuned artifact present"

    def _get_pipeline(self):
        if DebertaModel._pipeline is None:
            from transformers import pipeline

            DebertaModel._pipeline = pipeline(
                "text-classification",
                model=self.artifact_path(),
                top_k=None,
                truncation=True,
                max_length=512,
            )
        return DebertaModel._pipeline

    def predict(self, context: ModelContext) -> AIPredictionOutput:
        available, reason = self.is_available()
        if not available:
            from app.core.errors import ModelUnavailable

            raise ModelUnavailable(reason)

        scores = self._get_pipeline()(context.text()[:2000])[0]
        best = max(scores, key=lambda s: s["score"])
        label = str(best["label"]).lower().replace("label_", "")
        category = label if label in CATEGORY_KEYS else context.event.category
        category_confidence = float(best["score"])

        # Directional mapping stays transparent: baseline with the model's category.
        adjusted_context = ModelContext(
            event=context.event.__class__(**{**context.event.__dict__, "category": category}),
            instrument=context.instrument,
            horizon_days=context.horizon_days,
            impact_prior=CATEGORY_BY_KEY.get(category, None).impact_prior if category in CATEGORY_BY_KEY else context.impact_prior,
            market_features=context.market_features,
        )
        baseline = BaselineHeuristicModel().predict(adjusted_context)
        baseline.explanation = (
            f"DeBERTa classified the event as '{category}' "
            f"(confidence {category_confidence:.3f}). Directional probabilities come from the "
            f"transparent baseline mapping, not from DeBERTa, and are uncalibrated. "
            + baseline.explanation
        )
        baseline.event_category = category
        baseline.model_name = "deberta-v3-financial-events"
        baseline.model_version = self.version
        baseline.is_calibrated = False
        return baseline
