"""Colab / research worker API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class MLJobCreate(BaseModel):
    kind: Literal["inference", "training", "backtest", "evaluation"] = "inference"
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=128)
    experiment_run_id: str | None = None


class MLJobOut(BaseModel):
    id: str
    kind: str
    status: str
    payload: dict[str, Any]
    result: dict[str, Any] | None = None
    claimed_by: str | None = None
    claimed_at: datetime | None = None
    lease_expires_at: datetime | None = None
    attempts: int
    error: str | None = None
    created_at: datetime
    completed_at: datetime | None = None


class MLJobClaimRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=128)
    lease_seconds: int = Field(default=900, ge=60, le=24 * 3600)


class MLJobHeartbeat(BaseModel):
    worker_id: str
    current_job_id: str | None = None
    current_model: str | None = None
    extend_lease_seconds: int | None = Field(default=None, ge=60, le=24 * 3600)
    meta: dict[str, Any] = Field(default_factory=dict)


class ModelRegistration(BaseModel):
    name: str
    version: str
    kind: str = "research"
    provider: str = "colab"
    description: str | None = None
    weights_uri: str | None = None
    weights_license: str | None = None
    training_dataset_license: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True


class ModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    version: str
    kind: str
    provider: str
    description: str | None = None
    weights_uri: str | None = None
    weights_license: str | None = None
    training_dataset_license: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    is_active: bool
    created_at: datetime


class ExperimentCreate(BaseModel):
    name: str
    notebook: str | None = None
    model_id: str | None = None
    dataset_id: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None
    # Reproducibility snapshot (optional; historical callers stay valid).
    dataset_version: str | None = None
    dataset_start: datetime | None = None
    dataset_end: datetime | None = None
    feature_config: dict[str, Any] = Field(default_factory=dict)
    target_definition: str | None = None
    horizon_days: int | None = Field(default=None, ge=1, le=30)
    split_methodology: str | None = None
    embargo_config: dict[str, Any] = Field(default_factory=dict)
    sample_sizes: dict[str, Any] = Field(default_factory=dict)
    runtime_environment: dict[str, Any] = Field(default_factory=dict)
    protocol_version: str | None = None


class ExperimentUpdate(BaseModel):
    status: Literal["running", "completed", "failed"] | None = None
    metrics: dict[str, Any] | None = None
    artifacts: dict[str, Any] | None = None
    notes: str | None = None


class ExperimentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    model_id: str | None = None
    dataset_id: str | None = None
    status: str
    notebook: str | None = None
    params: dict[str, Any]
    metrics: dict[str, Any]
    artifacts: dict[str, Any]
    notes: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    dataset_version: str | None = None
    dataset_start: datetime | None = None
    dataset_end: datetime | None = None
    feature_config: dict[str, Any] = Field(default_factory=dict)
    target_definition: str | None = None
    horizon_days: int | None = None
    split_methodology: str | None = None
    embargo_config: dict[str, Any] = Field(default_factory=dict)
    sample_sizes: dict[str, Any] = Field(default_factory=dict)
    runtime_environment: dict[str, Any] = Field(default_factory=dict)
    protocol_version: str | None = None


class ExperimentComparisonOut(BaseModel):
    experiments: list[ExperimentOut]
    differing_fields: dict[str, list[Any]] = Field(default_factory=dict)
    note: str = "Comparison is read-only; historical experiment records are never modified."


class WorkerOut(BaseModel):
    worker_id: str
    name: str | None = None
    last_seen_at: datetime
    current_job_id: str | None = None
    current_lease_expires_at: datetime | None = None
    lease_expired: bool = False
    current_model: str | None = None
    jobs_completed: int
    jobs_failed: int
    last_prediction_at: datetime | None = None
    is_online: bool = False
    meta: dict[str, Any] = Field(default_factory=dict)


class ColabStatus(BaseModel):
    connected: bool
    workers: list[WorkerOut]
    online_workers: int = 0
    total_workers: int = 0
    pending_jobs: int
    running_jobs: int
    completed_jobs: int
    failed_jobs: int
    expired_leases: int = 0
    stuck_jobs: int = 0
    failed_jobs_1h: int = 0
    completed_experiments: int = 0
    last_heartbeat: datetime | None
    last_prediction_at: datetime | None
    active_experiment: ExperimentOut | None = None
    current_model: str | None = None
    availability_note: str = (
        "Colab runtimes are pull-based and not continuously available; "
        "online status reflects heartbeats within the configured window only."
    )


class MLResultSubmission(BaseModel):
    """Worker-submitted inference results.

    Each item is validated as a full AIPredictionOutput before persistence.
    """

    worker_id: str
    model_name: str
    model_version: str
    metrics: dict[str, Any] = Field(default_factory=dict)
    predictions: list[dict[str, Any]] = Field(default_factory=list)
    logs: str | None = None
    experiment_metrics: dict[str, Any] = Field(default_factory=dict)


class MLResultAck(BaseModel):
    job_id: str
    status: str
    accepted_predictions: int
    rejected_predictions: int
    errors: list[str] = Field(default_factory=list)
    idempotent_replay: bool = False


class MetricsOut(BaseModel):
    by_model: list[dict[str, Any]]
    by_horizon: dict[str, dict[str, Any]]
    evaluated_predictions: int
    pending_predictions: int
    synthetic_evaluations: int
    generated_at: datetime
    disclaimer: str
