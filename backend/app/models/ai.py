"""Model registry, immutable predictions, outcomes, experiments, Colab jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin


class ModelRegistry(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "model_registry"
    __table_args__ = (UniqueConstraint("name", "version", name="uq_model_name_version"),)

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="baseline")  # baseline|finbert|deberta|qwen|xgboost|ensemble
    inference_key: Mapped[str | None] = mapped_column(String(64), index=True)
    provider: Mapped[str] = mapped_column(String(64), default="local")
    description: Mapped[str | None] = mapped_column(Text)
    weights_uri: Mapped[str | None] = mapped_column(String(512))
    weights_license: Mapped[str | None] = mapped_column(String(128))
    training_dataset_license: Mapped[str | None] = mapped_column(String(128))
    config: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    registered_by: Mapped[str | None] = mapped_column(String(64))

    predictions: Mapped[list["Prediction"]] = relationship(back_populates="model")


class Prediction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An immutable prediction snapshot.

    Rows are never updated in place. Evaluation writes PredictionOutcome rows.
    """

    __tablename__ = "predictions"
    __table_args__ = (
        Index("ix_predictions_event", "event_id"),
        Index("ix_predictions_instrument", "instrument_id"),
        Index("ix_predictions_model", "model_id"),
        Index("ix_predictions_status", "status"),
        UniqueConstraint(
            "event_id", "instrument_id", "model_id", "horizon_days", "predicted_at",
            name="uq_prediction_snapshot",
        ),
    )

    event_id: Mapped[str] = mapped_column(ForeignKey("news_events.id"), nullable=False)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    model_id: Mapped[str] = mapped_column(ForeignKey("model_registry.id"), nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False)  # 1, 3, 5
    direction: Mapped[str] = mapped_column(String(16), nullable=False)  # bullish|bearish|neutral|uncertain
    impact_category: Mapped[str] = mapped_column(String(16), default="low")  # low|medium|high|critical
    sentiment: Mapped[str] = mapped_column(String(16), default="neutral")
    p_bullish: Mapped[float] = mapped_column(Float, nullable=False)
    p_bearish: Mapped[float] = mapped_column(Float, nullable=False)
    p_neutral: Mapped[float] = mapped_column(Float, nullable=False)
    expected_abnormal_return: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    is_calibrated: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence_quality: Mapped[float] = mapped_column(Float, default=0.5)
    novelty: Mapped[float] = mapped_column(Float, default=0.5)
    explanation: Mapped[str | None] = mapped_column(Text)
    risk_factors: Mapped[list[str]] = mapped_column(JSONType, default=list)
    missing_information: Mapped[list[str]] = mapped_column(JSONType, default=list)
    source_urls: Mapped[list[str]] = mapped_column(JSONType, default=list)
    features: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    input_hash: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(32), default="PREDICTED")
    # PREDICTED -> WAITING_FOR_OUTCOME -> OUTCOME_AVAILABLE -> EVALUATED
    #                        \-> EXPIRED (justified)  \-> INVALIDATED (reason required)
    predicted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    outcome_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expiry_reason: Mapped[str | None] = mapped_column(Text)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidation_reason: Mapped[str | None] = mapped_column(Text)
    # What the system knew when the prediction was generated (prices as-of,
    # source reliability, timestamps) - frozen with the prediction.
    data_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)

    model: Mapped[ModelRegistry] = relationship(back_populates="predictions")
    outcome: Mapped["PredictionOutcome | None"] = relationship(back_populates="prediction", uselist=False)


class PredictionOutcome(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "prediction_outcomes"

    prediction_id: Mapped[str] = mapped_column(
        ForeignKey("predictions.id"), unique=True, nullable=False
    )
    reference_price: Mapped[float | None] = mapped_column(Float)
    future_price: Mapped[float | None] = mapped_column(Float)
    benchmark_reference: Mapped[float | None] = mapped_column(Float)
    benchmark_future: Mapped[float | None] = mapped_column(Float)
    stock_return: Mapped[float | None] = mapped_column(Float)
    benchmark_return: Mapped[float | None] = mapped_column(Float)
    abnormal_return: Mapped[float | None] = mapped_column(Float)
    outcome_label: Mapped[str] = mapped_column(String(16), default="unknown")  # bullish|bearish|neutral|unknown
    reference_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    future_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price_source: Mapped[str] = mapped_column(String(64), default="unknown")
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    # Traceability: every number points back to exact stored price bars.
    horizon_days: Mapped[int | None] = mapped_column(Integer)
    reference_bar_id: Mapped[str | None] = mapped_column(String(36))
    future_bar_id: Mapped[str | None] = mapped_column(String(36))
    benchmark_instrument_id: Mapped[str | None] = mapped_column(String(36))
    benchmark_reference_bar_id: Mapped[str | None] = mapped_column(String(36))
    benchmark_future_bar_id: Mapped[str | None] = mapped_column(String(36))
    stock_price_method: Mapped[str] = mapped_column(String(24), default="close")
    benchmark_price_method: Mapped[str | None] = mapped_column(String(24))
    benchmark_alignment: Mapped[str | None] = mapped_column(String(24))
    outcome_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)

    prediction: Mapped[Prediction] = relationship(back_populates="outcome")


class ExperimentRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "experiment_runs"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    model_id: Mapped[str | None] = mapped_column(ForeignKey("model_registry.id"))
    dataset_id: Mapped[str | None] = mapped_column(ForeignKey("datasets.id"))
    status: Mapped[str] = mapped_column(String(24), default="running")  # running|completed|failed
    notebook: Mapped[str | None] = mapped_column(String(255))
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    artifacts: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    notes: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Reproducibility snapshot (all optional so historical runs stay valid).
    dataset_version: Mapped[str | None] = mapped_column(String(64))
    dataset_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dataset_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    feature_config: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    target_definition: Mapped[str | None] = mapped_column(Text)
    horizon_days: Mapped[int | None] = mapped_column(Integer)
    split_methodology: Mapped[str | None] = mapped_column(String(128))
    embargo_config: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    sample_sizes: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    runtime_environment: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    protocol_version: Mapped[str | None] = mapped_column(String(32))
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), index=True)


class Dataset(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "datasets"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[str] = mapped_column(String(32), default="v1")
    description: Mapped[str | None] = mapped_column(Text)
    storage_uri: Mapped[str | None] = mapped_column(String(512))
    checksum: Mapped[str | None] = mapped_column(String(128))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    split_config: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)


class MLJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Pull-based job queue for Colab / local research workers."""

    __tablename__ = "ml_jobs"
    __table_args__ = (
        Index("ix_ml_jobs_status_created", "status", "created_at"),
        Index("ix_ml_jobs_owner", "owner_user_id"),
    )
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))

    kind: Mapped[str] = mapped_column(String(32), default="inference")  # inference|training|backtest|evaluation
    status: Mapped[str] = mapped_column(String(24), default="PENDING")
    # PENDING -> CLAIMED -> RUNNING -> SUCCEEDED | FAILED | EXPIRED
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    result_hash: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    claimed_by: Mapped[str | None] = mapped_column(String(128))
    claimed_token_id: Mapped[str | None] = mapped_column(ForeignKey("api_tokens.id"))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    experiment_run_id: Mapped[str | None] = mapped_column(ForeignKey("experiment_runs.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MLWorker(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Heartbeat / presence of a Colab or local research worker."""

    __tablename__ = "ml_workers"

    worker_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    name: Mapped[str | None] = mapped_column(String(255))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    current_job_id: Mapped[str | None] = mapped_column(String(36))
    current_model: Mapped[str | None] = mapped_column(String(128))
    jobs_completed: Mapped[int] = mapped_column(Integer, default=0)
    jobs_failed: Mapped[int] = mapped_column(Integer, default=0)
    last_prediction_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)
