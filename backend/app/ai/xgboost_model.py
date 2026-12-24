"""XGBoost adapter for text + market features (optional artifact required).

Expects a serialized classifier trained on features.py's stable vector, with
class order [bearish, neutral, bullish] recorded in the artifact metadata, and
optionally a regressor for expected abnormal return.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

from app.ai.base import InferenceModel, ModelContext
from app.ai.features import FEATURE_NAMES, build_feature_vector
from app.schemas.predictions import AIPredictionOutput, DirectionalProbabilities


class XGBoostModel(InferenceModel):
    key = "xgboost"
    display_name = "XGBoost market-impact model"
    version = "1.0.0"
    kind = "xgboost"
    requires = ("xgboost", "joblib")

    _classifier = None
    _regressor = None

    def artifact_dir(self) -> Path | None:
        raw = os.environ.get("XGBOOST_MODEL_DIR")
        return Path(raw) if raw else None

    def is_available(self) -> tuple[bool, str]:
        for module in self.requires:
            if importlib.util.find_spec(module) is None:
                return False, f"missing dependency: {module} (install requirements-ml.txt)"
        directory = self.artifact_dir()
        if not directory:
            return False, "XGBOOST_MODEL_DIR is not set"
        if not (directory / "classifier.json").exists():
            return False, f"missing classifier artifact in {directory}"
        return True, "XGBoost artifacts present"

    def _load(self):
        import joblib
        import xgboost as xgb

        directory = self.artifact_dir()
        assert directory is not None
        if XGBoostModel._classifier is None:
            classifier = xgb.XGBClassifier()
            classifier.load_model(str(directory / "classifier.json"))
            XGBoostModel._classifier = classifier
        if XGBoostModel._regressor is None and (directory / "regressor.json").exists():
            regressor = xgb.XGBRegressor()
            regressor.load_model(str(directory / "regressor.json"))
            XGBoostModel._regressor = regressor
        meta_path = directory / "metadata.json"
        metadata = json.loads(meta_path.read_text()) if meta_path.exists() else {}
        return XGBoostModel._classifier, XGBoostModel._regressor, metadata

    def predict(self, context: ModelContext) -> AIPredictionOutput:
        available, reason = self.is_available()
        if not available:
            from app.core.errors import ModelUnavailable

            raise ModelUnavailable(reason)

        classifier, regressor, metadata = self._load()
        vector = build_feature_vector(context)
        expected_features = getattr(classifier, "n_features_in_", len(FEATURE_NAMES))
        if expected_features != len(vector):
            from app.core.errors import ModelUnavailable

            raise ModelUnavailable(
                f"XGBoost artifact expects {expected_features} features but the current "
                f"vector has {len(vector)}; retrain with feature schema {FEATURE_NAMES}"
            )

        probabilities = classifier.predict_proba([vector])[0]
        class_order = metadata.get("class_order", ["bearish", "neutral", "bullish"])
        by_class = {cls: float(p) for cls, p in zip(class_order, probabilities)}
        probs = DirectionalProbabilities(
            bullish=by_class.get("bullish", 0.0),
            bearish=by_class.get("bearish", 0.0),
            neutral=by_class.get("neutral", 0.0),
        ).normalized()

        expected_return = None
        if regressor is not None:
            expected_return = round(float(regressor.predict([vector])[0]), 5)

        best = probs.argmax_direction()
        max_prob = max(probs.bullish, probs.bearish, probs.neutral)
        direction = "uncertain" if max_prob < 0.4 else best
        impact = "high" if max_prob > 0.7 else "medium" if max_prob > 0.5 else "low"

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
            model_confidence=round(max_prob, 4),
            evidence_quality=context.event.evidence_quality,
            event_novelty=context.event.novelty,
            explanation=(
                f"XGBoost on {len(FEATURE_NAMES)} text/context features produced "
                f"bullish={probs.bullish:.3f}, bearish={probs.bearish:.3f}, "
                f"neutral={probs.neutral:.3f}. Tree ensembles are not inherently calibrated."
            ),
            source_urls=[context.event.url] if context.event.url and context.event.url.startswith("http") else [],
            risk_factors=["Feature set excludes fundamentals and order-flow information"],
            missing_information=["Calibration artifact not verified for this model"],
            model_name="xgboost-market-impact",
            model_version=self.version,
            is_calibrated=bool(metadata.get("calibrated", False)),
        )
