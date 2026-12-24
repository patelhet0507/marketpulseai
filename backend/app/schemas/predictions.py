"""Prediction schemas, including the strict structured AI output contract."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.common import ORMBase

Direction = Literal["bullish", "bearish", "neutral", "uncertain"]
ImpactCategory = Literal["low", "medium", "high", "critical"]
Sentiment = Literal["positive", "negative", "neutral", "mixed"]
HorizonDays = Literal[1, 3, 5]
PredictionStatus = Literal[
    "PREDICTED", "WAITING_FOR_OUTCOME", "OUTCOME_AVAILABLE", "EVALUATED"
]


class DirectionalProbabilities(BaseModel):
    """Probabilities must form a distribution over the three outcomes."""

    bullish: float = Field(ge=0, le=1)
    bearish: float = Field(ge=0, le=1)
    neutral: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def sums_to_one(self) -> "DirectionalProbabilities":
        total = self.bullish + self.bearish + self.neutral
        if abs(total - 1.0) > 0.01:
            raise ValueError(f"Directional probabilities must sum to 1 (got {total:.4f})")
        return self

    def normalized(self) -> "DirectionalProbabilities":
        total = self.bullish + self.bearish + self.neutral
        if total <= 0:
            return DirectionalProbabilities(bullish=1 / 3, bearish=1 / 3, neutral=1 / 3)
        return DirectionalProbabilities(
            bullish=round(self.bullish / total, 6),
            bearish=round(self.bearish / total, 6),
            neutral=round(1 - round(self.bullish / total, 6) - round(self.bearish / total, 6), 6),
        )

    def argmax_direction(self) -> Direction:
        pairs = {"bullish": self.bullish, "bearish": self.bearish, "neutral": self.neutral}
        direction = max(pairs, key=pairs.get)
        return direction  # type: ignore[return-value]


class AIPredictionOutput(BaseModel):
    """Validated output of any inference model, independent of implementation."""

    event_category: str = Field(min_length=1, max_length=64)
    ticker: str = Field(min_length=1, max_length=32)
    exchange: str = Field(min_length=1, max_length=16)
    company_name: str = Field(min_length=1, max_length=255)
    sentiment: Sentiment
    direction: Direction
    impact_category: ImpactCategory
    probabilities: DirectionalProbabilities
    expected_abnormal_return: float | None = Field(default=None, ge=-0.5, le=0.5)
    horizon_days: HorizonDays
    model_confidence: float = Field(ge=0, le=1)
    evidence_quality: float = Field(ge=0, le=1)
    event_novelty: float = Field(ge=0, le=1)
    explanation: str = Field(min_length=10, max_length=4000)
    source_urls: list[str] = Field(default_factory=list, max_length=20)
    risk_factors: list[str] = Field(default_factory=list, max_length=20)
    missing_information: list[str] = Field(default_factory=list, max_length=20)
    model_name: str = "unknown"
    model_version: str = "0"
    is_calibrated: bool = False

    @field_validator("source_urls")
    @classmethod
    def urls_must_be_http(cls, urls: list[str]) -> list[str]:
        for url in urls:
            if not url.startswith(("http://", "https://")):
                raise ValueError(f"Source URL must be http(s): {url!r}")
        return urls

    @model_validator(mode="after")
    def direction_matches_probabilities(self) -> "AIPredictionOutput":
        probs = self.probabilities
        best = probs.argmax_direction()
        max_p = max(probs.bullish, probs.bearish, probs.neutral)
        if self.direction == "uncertain":
            # Uncertain is only meaningful when no outcome clearly dominates.
            if max_p > 0.7:
                raise ValueError("'uncertain' direction is inconsistent with a dominant probability")
            return self
        if self.direction == "neutral":
            if best not in {"neutral"} and max_p > 0.6:
                raise ValueError("neutral direction conflicts with dominant bullish/bearish probability")
            return self
        if best != self.direction and max_p > 0.6:
            raise ValueError(
                f"direction={self.direction!r} conflicts with dominant probability {best!r} ({max_p:.2f})"
            )
        return self


class PredictionOut(ORMBase):
    id: str
    event_id: str
    instrument_id: str
    model_id: str
    model_name: str | None = None
    model_version: str | None = None
    horizon_days: int
    direction: str
    impact_category: str
    sentiment: str
    p_bullish: float
    p_bearish: float
    p_neutral: float
    expected_abnormal_return: float | None = None
    confidence: float
    is_calibrated: bool
    evidence_quality: float
    novelty: float
    explanation: str | None = None
    risk_factors: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    source_urls: list[str] = Field(default_factory=list)
    features: dict = Field(default_factory=dict)
    data_snapshot: dict = Field(default_factory=dict)
    status: str
    predicted_at: datetime
    outcome_available_at: datetime | None = None
    expires_at: datetime | None = None
    expired_at: datetime | None = None
    expiry_reason: str | None = None
    invalidated_at: datetime | None = None
    invalidation_reason: str | None = None
    is_synthetic: bool = False
    ticker: str | None = None
    company_name: str | None = None
    exchange: str | None = None
    headline: str | None = None
    outcome: "OutcomeOut | None" = None


class OutcomeOut(ORMBase):
    id: str
    prediction_id: str
    reference_price: float | None = None
    future_price: float | None = None
    benchmark_reference: float | None = None
    benchmark_future: float | None = None
    stock_return: float | None = None
    benchmark_return: float | None = None
    abnormal_return: float | None = None
    outcome_label: str
    reference_at: datetime | None = None
    future_at: datetime | None = None
    evaluated_at: datetime
    price_source: str
    is_synthetic: bool
    horizon_days: int | None = None
    reference_bar_id: str | None = None
    future_bar_id: str | None = None
    benchmark_instrument_id: str | None = None
    benchmark_ticker: str | None = None
    benchmark_reference_bar_id: str | None = None
    benchmark_future_bar_id: str | None = None
    stock_price_method: str = "close"
    benchmark_price_method: str | None = None
    benchmark_alignment: str | None = None
    outcome_available_at: datetime | None = None


class InvalidateRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=2000)


class PredictionRequest(BaseModel):
    instrument_ids: list[str] | None = None
    horizon_days: HorizonDays = 3
    model_keys: list[str] | None = None  # registry names; None = all active


class EvaluateRequest(BaseModel):
    allow_synthetic: bool = False


class LeaderboardRow(BaseModel):
    model_id: str
    model_name: str
    model_version: str
    horizon_days: int | None = None
    predictions: int
    evaluated: int
    pending: int
    accuracy: float | None = None
    balanced_accuracy: float | None = None
    precision: float | None = None
    recall: float | None = None
    f1: float | None = None
    brier_score: float | None = None
    calibration_error: float | None = None
    mae_abnormal_return: float | None = None
    synthetic_evaluated: int = 0
    note: str | None = None


class AccuracySummary(BaseModel):
    models: list[LeaderboardRow]
    by_market: dict[str, dict] = Field(default_factory=dict)
    by_event_category: dict[str, dict] = Field(default_factory=dict)
    by_horizon: dict[str, dict] = Field(default_factory=dict)
    evaluated_total: int = 0
    pending_total: int = 0
    data_mode: str = "live"
    disclaimer: str = (
        "Metrics are computed only from evaluated predictions with stored outcomes. "
        "High directional accuracy does not imply profitability."
    )


class PredictionRunReport(BaseModel):
    created: list[PredictionOut] = Field(default_factory=list)
    skipped: list[dict] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


PredictionOut.model_rebuild()
