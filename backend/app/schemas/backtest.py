"""Backtesting request/response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class BacktestRequest(BaseModel):
    model_ids: list[str] | None = None
    horizon_days: int = Field(default=3, ge=1, le=5)
    train_ratio: float = Field(default=0.70, ge=0.5, le=0.9)
    validation_ratio: float = Field(default=0.15, ge=0.05, le=0.3)
    embargo_days: int = Field(default=5, ge=0, le=30)
    min_events: int = Field(default=10, ge=3)


class SplitSummary(BaseModel):
    train: int
    validation: int
    test: int
    train_end: datetime | None = None
    validation_end: datetime | None = None
    embargo_days: int
    duplicate_events_across_splits: int = 0


class MetricsBlock(BaseModel):
    n: int
    accuracy: float | None = None
    balanced_accuracy: float | None = None
    precision: float | None = None
    recall: float | None = None
    f1: float | None = None
    roc_auc: float | None = None
    pr_auc: float | None = None
    brier_score: float | None = None
    calibration_error: float | None = None
    mae_abnormal_return: float | None = None
    false_positives_per_day: float | None = None


class ModelBacktestResult(BaseModel):
    model_id: str
    model_name: str
    model_version: str
    metrics: MetricsBlock
    baselines: dict[str, MetricsBlock] = Field(default_factory=dict)
    calibration_bins: list[dict[str, Any]] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class BacktestResponse(BaseModel):
    run_id: str
    horizon_days: int
    split: SplitSummary
    models: list[ModelBacktestResult]
    events_total: int
    events_evaluated: int
    created_at: datetime
    data_mode: str
    protocol_version: str = "research-validation-v1"
    integrity: dict[str, Any] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
    disclaimer: str
