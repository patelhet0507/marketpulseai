"""Research validation, evaluation and model-comparison contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

EvaluationStatus = Literal[
    "EVALUATED",
    "PARTIALLY_EVALUATED",
    "INSUFFICIENT_DATA",
    "NOT_EVALUATED",
    "MODEL_UNAVAILABLE",
]


class CalibrationBinOut(BaseModel):
    bin: str
    count: int
    avg_confidence: float
    accuracy: float


class ConfusionMatrixOut(BaseModel):
    labels: list[str]
    matrix: list[list[int]]


class DirectionMetricsOut(BaseModel):
    status: EvaluationStatus
    n: int = 0
    evaluable: int = 0
    abstentions: int = 0
    coverage: float | None = None
    accuracy: float | None = None
    accuracy_conservative: float | None = None
    balanced_accuracy: float | None = None
    precision: float | None = None
    recall: float | None = None
    f1: float | None = None
    roc_auc: float | None = None
    pr_auc: float | None = None
    brier_score: float | None = None
    calibration_error: float | None = None
    confusion: ConfusionMatrixOut | None = None
    calibration_bins: list[CalibrationBinOut] = Field(default_factory=list)


class ReturnMetricsOut(BaseModel):
    status: EvaluationStatus
    n: int = 0
    mae: float | None = None
    rmse: float | None = None
    mean_abnormal_return: float | None = None
    median_abnormal_return: float | None = None
    error_quantiles: dict[str, float] = Field(default_factory=dict)
    absolute_error_quantiles: dict[str, float] = Field(default_factory=dict)


class OperationalMetricsOut(BaseModel):
    evaluated_predictions: int = 0
    awaiting_outcomes: int = 0
    expired: int = 0
    invalidated: int = 0
    excluded_synthetic: int = 0
    exclusion_reasons: dict[str, int] = Field(default_factory=dict)
    false_positive_rate: float | None = None
    false_positive_n: int = 0
    false_negative_rate: float | None = None
    false_negative_n: int = 0
    high_impact_precision: float | None = None
    high_impact_n: int = 0


class EvaluationWindowOut(BaseModel):
    event_start: datetime | None = None
    event_end: datetime | None = None
    evaluated_start: datetime | None = None
    evaluated_end: datetime | None = None


class ModelEvaluationOut(BaseModel):
    model_id: str
    model_name: str
    model_version: str
    horizon_days: int
    status: EvaluationStatus
    direction: DirectionMetricsOut
    returns: ReturnMetricsOut
    operational: OperationalMetricsOut
    window: EvaluationWindowOut
    notes: list[str] = Field(default_factory=list)


class BreakdownRowOut(BaseModel):
    group: str
    n: int
    status: EvaluationStatus
    accuracy: float | None = None
    balanced_accuracy: float | None = None
    brier_score: float | None = None


class DatasetCoverageOut(BaseModel):
    instruments_total: int = 0
    instruments_with_prices: int = 0
    benchmark_instruments: list[str] = Field(default_factory=list)
    horizons_with_outcomes: list[int] = Field(default_factory=list)
    predictions_total: int = 0
    predictions_evaluated: int = 0
    predictions_waiting: int = 0
    predictions_expired: int = 0
    predictions_invalidated: int = 0
    synthetic_predictions: int = 0
    min_samples: int = 10


class ResearchEvaluationOut(BaseModel):
    generated_at: datetime
    data_mode: str
    min_samples: int
    models: list[ModelEvaluationOut]
    by_market: list[BreakdownRowOut]
    by_sector: list[BreakdownRowOut]
    by_event_category: list[BreakdownRowOut]
    by_horizon: list[BreakdownRowOut]
    status_summary: dict[str, int]
    coverage: DatasetCoverageOut
    window: EvaluationWindowOut
    notes: list[str] = Field(default_factory=list)
    disclaimer: str


class LifecycleSummaryOut(BaseModel):
    total: int
    by_status: dict[str, int] = Field(default_factory=dict)
    predicted: int = 0
    waiting: int = 0
    outcome_available: int = 0
    evaluated: int = 0
    expired: int = 0
    invalidated: int = 0
    earliest_predicted_at: datetime | None = None
    latest_predicted_at: datetime | None = None
    notes: list[str] = Field(default_factory=list)


class MaturityStatsOut(BaseModel):
    examined: int
    waiting: int
    outcome_available: int
    expired: int
    skipped: int
    reasons: dict[str, int] = Field(default_factory=dict)
    generated_at: datetime


class InvalidateRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=2000)


class ComparisonRowOut(BaseModel):
    model_id: str | None = None
    model_name: str
    model_version: str
    role: Literal["MODEL", "REFERENCE"] = "MODEL"
    availability: Literal["AVAILABLE", "NOT_AVAILABLE"] = "AVAILABLE"
    availability_reason: str | None = None
    predictions: int = 0
    evaluated: int = 0
    common_evaluated: int = 0
    accuracy_common: float | None = None
    balanced_accuracy_common: float | None = None
    brier_common: float | None = None
    horizons: list[int] = Field(default_factory=list)
    status: EvaluationStatus = "NOT_EVALUATED"
    note: str | None = None


class ModelComparisonOut(BaseModel):
    generated_at: datetime
    horizon_days: int | None
    common_keys: int
    populations_identical: bool
    rows: list[ComparisonRowOut]
    disclaimer: str
