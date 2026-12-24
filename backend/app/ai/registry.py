"""Inference model registry.

The database model_registry links a persisted model record to an adapter key
via config.inference_key. Adapters are stateless and interchangeable.
"""

from __future__ import annotations

from app.ai.base import InferenceModel
from app.ai.baseline import BaselineHeuristicModel
from app.ai.deberta import DebertaModel
from app.ai.ensemble import EnsembleModel
from app.ai.finbert import FinBertModel
from app.ai.qwen import QwenModel
from app.ai.xgboost_model import XGBoostModel

MODEL_FACTORIES: dict[str, type[InferenceModel]] = {
    "baseline": BaselineHeuristicModel,
    "finbert": FinBertModel,
    "deberta": DebertaModel,
    "qwen": QwenModel,
    "xgboost": XGBoostModel,
}


def get_inference_model(key: str) -> InferenceModel:
    if key == "ensemble":
        return EnsembleModel()
    factory = MODEL_FACTORIES.get(key)
    if factory is None:
        from app.core.errors import ModelUnavailable

        raise ModelUnavailable(f"Unknown inference model adapter: {key}")
    return factory()


def build_ensemble_members() -> list[InferenceModel]:
    return [
        BaselineHeuristicModel(),
        FinBertModel(),
        DebertaModel(),
        QwenModel(),
        XGBoostModel(),
    ]


def list_inference_models() -> list[dict]:
    models: list[InferenceModel] = [factory() for factory in MODEL_FACTORIES.values()]
    models.append(EnsembleModel())
    return [model.descriptor() for model in models]


def default_model_keys() -> list[str]:
    return ["baseline", "finbert", "deberta", "qwen", "xgboost", "ensemble"]
