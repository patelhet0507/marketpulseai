"""Google Colab / research worker job exchange.

Pull-based queue with leases, heartbeats, idempotent result submission and
server-side validation. A Job payload tells the notebook which events to score;
the notebook returns structured predictions which are validated here before
they become immutable Prediction rows.

Security notes:
- Experiment bearer tokens are validated by the API layer, never exposed to
  frontend JavaScript.
- A worker's self-reported ``is_calibrated`` flag is ignored. Calibration is
  only trusted when the registered model row has been vetted server-side.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, ValidationFailure
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.ai import (
    ExperimentRun,
    MLJob,
    MLWorker,
    ModelRegistry,
    Prediction,
    PredictionOutcome,
)
from app.models.events import NewsEvent
from app.models.market import Exchange, Instrument
from app.schemas.ml import (
    ColabStatus,
    ExperimentCreate,
    ExperimentOut,
    MLJobClaimRequest,
    MLJobCreate,
    MLJobHeartbeat,
    MLJobOut,
    MLResultAck,
    MLResultSubmission,
    MetricsOut,
    ModelOut,
    ModelRegistration,
    WorkerOut,
)
from app.schemas.predictions import AIPredictionOutput
from app.services import metrics as M

ONLINE_WINDOW = timedelta(minutes=10)


class WorkerPredictionItem(BaseModel):
    event_id: str
    instrument_id: str
    output: AIPredictionOutput


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _job_out(job: MLJob) -> MLJobOut:
    return MLJobOut(
        id=job.id,
        kind=job.kind,
        status=job.status,
        payload=job.payload or {},
        result=job.result,
        claimed_by=job.claimed_by,
        claimed_at=_aware(job.claimed_at),
        lease_expires_at=_aware(job.lease_expires_at),
        attempts=job.attempts,
        error=job.error,
        created_at=_aware(job.created_at),  # type: ignore[arg-type]
        completed_at=_aware(job.completed_at),
    )


class ColabService:
    def __init__(self, db: Session, settings: Settings):
        self.db = db
        self.settings = settings

    # -- jobs ----------------------------------------------------------------

    def create_job(self, data: MLJobCreate, *, owner_user_id: str | None = None) -> MLJobOut:
        if data.idempotency_key:
            existing = self.db.scalar(
                select(MLJob).where(MLJob.idempotency_key == data.idempotency_key)
            )
            if existing is not None:
                return _job_out(existing)
        job = MLJob(
            kind=data.kind,
            status="PENDING",
            payload=data.payload,
            idempotency_key=data.idempotency_key,
            experiment_run_id=data.experiment_run_id,
            owner_user_id=owner_user_id,
        )
        self.db.add(job)
        self.db.commit()
        return _job_out(job)

    def list_jobs(self, *, status: str | None = None, limit: int = 50, offset: int = 0) -> list[MLJobOut]:
        query = select(MLJob).order_by(MLJob.created_at.desc()).offset(offset).limit(limit)
        if status:
            query = query.where(MLJob.status == status)
        return [_job_out(job) for job in self.db.scalars(query).all()]

    def _expire_leases(self) -> int:
        from app.core.logging import log_event
        from app.services.audit import record_audit

        now = utcnow()
        jobs = self.db.scalars(
            select(MLJob).where(
                MLJob.status.in_(("CLAIMED", "RUNNING")),
                MLJob.lease_expires_at.is_not(None),
                MLJob.lease_expires_at < _aware(now),
            )
        ).all()
        for job in jobs:
            worker_id = job.claimed_by
            exhausted = job.attempts >= self.settings.colab_max_attempts
            job.status = "FAILED" if exhausted else "PENDING"
            job.error = "worker lease expired; retry limit reached" if exhausted else "worker lease expired; job returned to queue"
            job.completed_at = now if exhausted else None
            job.claimed_by = None
            job.claimed_at = None
            job.claimed_token_id = None
            job.lease_expires_at = None
            worker = self.db.scalar(select(MLWorker).where(MLWorker.worker_id == worker_id)) if worker_id else None
            if worker and worker.current_job_id == job.id:
                worker.current_job_id = None
                if exhausted:
                    worker.jobs_failed += 1
            log_event(
                get_logger(__name__), 30, "Worker lease expired",
                component="workers", job_id=job.id, job_name=job.kind,
                provider=worker_id, status="failed" if exhausted else "requeued",
                attempt=job.attempts, max_attempts=self.settings.colab_max_attempts,
            )
            record_audit(
                self.db, actor="system", action="worker.lease_expired", outcome="FAILURE",
                entity_type="ml_job", entity_id=job.id,
                detail={"kind": job.kind, "attempts": job.attempts},
            )
        if jobs:
            self.db.flush()
        return len(jobs)

    @staticmethod
    def _validate_worker_identity(ctx, worker_id: str) -> None:
        """A hashed worker token is bound to the worker name it was issued for."""
        if ctx is not None and getattr(ctx, "token_id", None) and not getattr(ctx, "allow_any_worker", False):
            if ctx.token_name != worker_id:
                from fastapi import HTTPException, status

                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Worker identity does not match the authenticated token",
                )

    def claim_next(self, request: MLJobClaimRequest, ctx=None) -> MLJobOut | None:
        self._validate_worker_identity(ctx, request.worker_id)
        self._expire_leases()
        query = (
            select(MLJob)
            .where(MLJob.status == "PENDING")
            .order_by(MLJob.created_at)
            .limit(1)
        )
        if self.db.bind is not None and self.db.bind.dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True)
        job = self.db.scalar(query)
        if job is None:
            self.db.commit()
            return None
        now = utcnow()
        job.status = "CLAIMED"
        job.claimed_by = request.worker_id
        job.claimed_token_id = getattr(ctx, "token_id", None) if ctx else None
        job.claimed_at = now
        job.lease_expires_at = now + timedelta(seconds=request.lease_seconds)
        job.attempts += 1
        self._touch_worker(request.worker_id, current_job_id=job.id)
        self.db.commit()
        return _job_out(job)

    def heartbeat(self, data: MLJobHeartbeat, ctx=None) -> WorkerOut:
        self._validate_worker_identity(ctx, data.worker_id)
        self._expire_leases()
        active_job = None
        if data.current_job_id:
            candidate = self.db.get(MLJob, data.current_job_id)
            lease_valid = bool(
                candidate and _aware(candidate.lease_expires_at) and _aware(candidate.lease_expires_at) > utcnow()
            )
            if candidate and candidate.claimed_by == data.worker_id and candidate.status in {"CLAIMED", "RUNNING"} and lease_valid:
                active_job = candidate
                active_job.status = "RUNNING"
                if data.extend_lease_seconds:
                    active_job.lease_expires_at = utcnow() + timedelta(seconds=data.extend_lease_seconds)
        worker = self._touch_worker(
            data.worker_id,
            current_job_id=active_job.id if active_job else None,
            current_model=data.current_model,
            meta=data.meta,
        )
        self.db.commit()
        return self._worker_out(worker, active_job)

    def _touch_worker(
        self,
        worker_id: str,
        *,
        current_job_id: str | None = None,
        current_model: str | None = None,
        meta: dict | None = None,
        completed: bool = False,
        failed: bool = False,
        prediction_at: datetime | None = None,
    ) -> MLWorker:
        from app.core.logging import log_event
        from app.services.audit import record_audit

        worker = self.db.scalar(select(MLWorker).where(MLWorker.worker_id == worker_id))
        if worker is None:
            worker = MLWorker(worker_id=worker_id, jobs_completed=0, jobs_failed=0, last_seen_at=utcnow())
            self.db.add(worker)
            self.db.flush()
            log_event(get_logger(__name__), 20, "Colab worker registered", component="workers",
                      provider=worker_id, status="registered", job_id=current_job_id)
            record_audit(
                self.db, actor="system", action="worker.register", outcome="SUCCESS",
                entity_type="ml_worker", entity_id=worker.id, detail={"worker_id": worker_id},
            )
        worker.last_seen_at = utcnow()
        # ``None`` is an explicit idle heartbeat / completed result and clears
        # stale current-job state rather than leaving a worker looking busy.
        worker.current_job_id = current_job_id
        if current_model is not None:
            worker.current_model = current_model
        if meta:
            worker.meta = {**(worker.meta or {}), **meta}
        if completed:
            worker.jobs_completed += 1
        if failed:
            worker.jobs_failed += 1
        if prediction_at is not None:
            worker.last_prediction_at = prediction_at
        self.db.flush()
        return worker

    def _worker_out(self, worker: MLWorker, current_job: MLJob | None = None) -> WorkerOut:
        last_seen = _aware(worker.last_seen_at)
        online = bool(last_seen and datetime.now(timezone.utc) - last_seen <= ONLINE_WINDOW)
        lease = _aware(current_job.lease_expires_at) if current_job else None
        lease_expired = bool(
            current_job
            and current_job.status in {"CLAIMED", "RUNNING"}
            and (lease is None or lease <= utcnow())
        )
        return WorkerOut(
            worker_id=worker.worker_id,
            name=worker.name,
            last_seen_at=last_seen,  # type: ignore[arg-type]
            current_job_id=worker.current_job_id,
            current_lease_expires_at=lease,
            lease_expired=lease_expired,
            current_model=worker.current_model,
            jobs_completed=worker.jobs_completed,
            jobs_failed=worker.jobs_failed,
            last_prediction_at=_aware(worker.last_prediction_at),
            is_online=online,
            meta=worker.meta or {},
        )

    # -- results -------------------------------------------------------------

    def submit_result(self, job_id: str, submission: MLResultSubmission, ctx=None) -> MLResultAck:
        self._validate_worker_identity(ctx, submission.worker_id)
        job = self.db.get(MLJob, job_id)
        if job is None:
            raise NotFoundError(f"ML job not found: {job_id}")
        if job.claimed_by and job.claimed_by != submission.worker_id:
            raise ConflictError("Job was claimed by another worker")

        canonical = json.dumps(submission.model_dump(mode="json"), sort_keys=True, default=str)
        digest = hashlib.sha256(canonical.encode()).hexdigest()

        if job.status == "SUCCEEDED":
            if job.result_hash == digest:
                return MLResultAck(
                    job_id=job.id,
                    status="SUCCEEDED",
                    accepted_predictions=(job.result or {}).get("accepted", 0),
                    rejected_predictions=(job.result or {}).get("rejected", 0),
                    idempotent_replay=True,
                )
            raise ConflictError("Job already completed with a different result; results are immutable")
        lease = _aware(job.lease_expires_at)
        if job.status in {"CLAIMED", "RUNNING"} and (lease is None or lease <= utcnow()):
            self._expire_leases()
            self.db.commit()
            raise ConflictError("Job lease expired; result rejected and job returned to queue")
        self._expire_leases()
        if job.status not in {"CLAIMED", "RUNNING"}:
            raise ConflictError(f"Job is not claimable for results (status={job.status})")

        model = self.db.scalar(
            select(ModelRegistry).where(
                ModelRegistry.name == submission.model_name,
                ModelRegistry.version == submission.model_version,
            )
        )
        if model is None:
            model = ModelRegistry(
                name=submission.model_name,
                version=submission.model_version,
                kind="research",
                provider="colab",
                description="Registered from a research worker submission.",
                weights_license="UNVERIFIED - worker supplied; vet before use",
                training_dataset_license="UNVERIFIED - worker supplied; vet before use",
                config={"calibration_verified": False},
                is_active=False,  # research models do not go live automatically
                registered_by=submission.worker_id,
            )
            self.db.add(model)
            self.db.flush()

        accepted = 0
        rejected = 0
        errors: list[str] = []
        now = utcnow()
        calibration_verified = bool((model.config or {}).get("calibration_verified"))

        for raw_item in submission.predictions:
            try:
                item = WorkerPredictionItem.model_validate(raw_item)
            except Exception as exc:
                rejected += 1
                errors.append(f"invalid item: {str(exc)[:300]}")
                continue
            event = self.db.get(NewsEvent, item.event_id)
            instrument = self.db.get(Instrument, item.instrument_id)
            if event is None or instrument is None:
                rejected += 1
                errors.append(f"unknown event/instrument: {item.event_id}/{item.instrument_id}")
                continue
            existing = self.db.scalar(
                select(Prediction).where(
                    Prediction.event_id == event.id,
                    Prediction.instrument_id == instrument.id,
                    Prediction.model_id == model.id,
                    Prediction.horizon_days == item.output.horizon_days,
                )
            )
            if existing is not None:
                rejected += 1
                errors.append(
                    f"prediction already exists (immutable): {event.id}/{instrument.id}/{item.output.horizon_days}"
                )
                continue

            exchange = self.db.get(Exchange, instrument.exchange_id)
            output = item.output
            # Server-authoritative identity fields.
            output.ticker = instrument.ticker
            output.exchange = exchange.code if exchange else "UNKNOWN"
            output.company_name = instrument.name
            is_calibrated = bool(output.is_calibrated and calibration_verified)

            self.db.add(
                Prediction(
                    event_id=event.id,
                    instrument_id=instrument.id,
                    model_id=model.id,
                    horizon_days=output.horizon_days,
                    direction=output.direction,
                    impact_category=output.impact_category,
                    sentiment=output.sentiment,
                    p_bullish=output.probabilities.bullish,
                    p_bearish=output.probabilities.bearish,
                    p_neutral=output.probabilities.neutral,
                    expected_abnormal_return=output.expected_abnormal_return,
                    confidence=output.model_confidence,
                    is_calibrated=is_calibrated,
                    evidence_quality=output.evidence_quality,
                    novelty=output.event_novelty,
                    explanation=output.explanation,
                    risk_factors=output.risk_factors,
                    missing_information=output.missing_information,
                    source_urls=output.source_urls,
                    features={
                        "worker_id": submission.worker_id,
                        "job_id": job.id,
                        "submitted_calibrated_flag_ignored": bool(
                            output.is_calibrated and not calibration_verified
                        ),
                    },
                    input_hash=hashlib.sha256(
                        f"{event.content_hash}|{instrument.id}|{model.id}|{output.horizon_days}".encode()
                    ).hexdigest(),
                    status="PREDICTED",
                    predicted_at=now,
                    is_synthetic=event.is_synthetic,
                )
            )
            accepted += 1

        # Connectivity-only jobs may legitimately return zero predictions.
        succeeded = accepted > 0 or bool((job.payload or {}).get("connectivity_test"))
        job.status = "SUCCEEDED" if succeeded else "FAILED"
        job.result = {
            "accepted": accepted,
            "rejected": rejected,
            "errors": errors[:50],
            "metrics": submission.metrics,
            "worker_id": submission.worker_id,
            "model": f"{submission.model_name}:{submission.model_version}",
            "logs": (submission.logs or "")[:8000] or None,
        }
        job.result_hash = digest
        job.completed_at = now
        if not succeeded:
            job.error = "; ".join(errors[:5]) or "No valid predictions submitted"

        self._touch_worker(
            submission.worker_id,
            completed=succeeded,
            failed=not succeeded,
            prediction_at=now if accepted else None,
            current_job_id=None,
        )

        if job.experiment_run_id:
            experiment = self.db.get(ExperimentRun, job.experiment_run_id)
            if experiment is not None:
                experiment.metrics = {**(experiment.metrics or {}), **submission.experiment_metrics}
                experiment.status = "completed" if succeeded else "failed"
                experiment.finished_at = now

        self.db.commit()
        return MLResultAck(
            job_id=job.id,
            status=job.status,
            accepted_predictions=accepted,
            rejected_predictions=rejected,
            errors=errors[:20],
        )

    # -- models / experiments -------------------------------------------------

    def register_model(self, data: ModelRegistration) -> ModelOut:
        existing = self.db.scalar(
            select(ModelRegistry).where(
                ModelRegistry.name == data.name, ModelRegistry.version == data.version
            )
        )
        if existing is not None:
            raise ConflictError(f"Model already registered: {data.name}@{data.version}")
        payload = data.model_dump()
        config = payload.pop("config", {})
        model = ModelRegistry(
            **payload,
            config={**config, "calibration_verified": bool(config.get("calibration_verified", False))},
            registered_by="api",
        )
        self.db.add(model)
        self.db.commit()
        return ModelOut.model_validate(model)

    def list_models(self) -> list[ModelOut]:
        rows = self.db.scalars(select(ModelRegistry).order_by(ModelRegistry.created_at.desc())).all()
        return [ModelOut.model_validate(row) for row in rows]

    def _visible_experiments(self, *, owner_user_id: str | None, view_all: bool):
        query = select(ExperimentRun)
        if not view_all:
            query = query.where(
                (ExperimentRun.owner_user_id == owner_user_id)
                | (ExperimentRun.owner_user_id.is_(None))
            )
        return query

    def create_experiment(self, data: ExperimentCreate, *, owner_user_id: str | None = None) -> ExperimentOut:
        experiment = ExperimentRun(
            owner_user_id=owner_user_id,
            name=data.name,
            notebook=data.notebook,
            model_id=data.model_id,
            dataset_id=data.dataset_id,
            params=data.params,
            notes=data.notes,
            status="running",
            started_at=utcnow(),
            dataset_version=data.dataset_version,
            dataset_start=data.dataset_start,
            dataset_end=data.dataset_end,
            feature_config=data.feature_config,
            target_definition=data.target_definition,
            horizon_days=data.horizon_days,
            split_methodology=data.split_methodology,
            embargo_config=data.embargo_config,
            sample_sizes=data.sample_sizes,
            runtime_environment=data.runtime_environment,
            protocol_version=data.protocol_version,
        )
        self.db.add(experiment)
        self.db.commit()
        return ExperimentOut.model_validate(experiment)

    def list_experiments(
        self, *, limit: int = 50, offset: int = 0, status: str | None = None,
        owner_user_id: str | None = None, view_all: bool = True,
    ) -> list[ExperimentOut]:
        query = (
            self._visible_experiments(owner_user_id=owner_user_id, view_all=view_all)
            .order_by(ExperimentRun.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        if status:
            query = query.where(ExperimentRun.status == status)
        return [ExperimentOut.model_validate(row) for row in self.db.scalars(query).all()]

    def compare_experiments(self, experiment_ids: list[str], *, owner_user_id: str | None = None, view_all: bool = True):
        from app.schemas.ml import ExperimentComparisonOut

        if len(experiment_ids) < 2:
            raise ValidationFailure("Provide at least two experiment ids to compare")
        rows = []
        for experiment_id in experiment_ids:
            row = self.db.scalar(
                self._visible_experiments(owner_user_id=owner_user_id, view_all=view_all)
                .where(ExperimentRun.id == experiment_id)
            )
            if row is None:
                raise NotFoundError(f"Experiment not found: {experiment_id}")
            rows.append(row)
        compare_fields = [
            "name", "model_id", "dataset_id", "dataset_version", "dataset_start", "dataset_end",
            "horizon_days", "split_methodology", "target_definition", "protocol_version",
            "feature_config", "embargo_config", "sample_sizes", "params", "metrics", "status",
        ]
        differing: dict[str, list] = {}
        for field in compare_fields:
            values = [getattr(row, field) for row in rows]
            if len({json.dumps(value, default=str, sort_keys=True) for value in values}) > 1:
                differing[field] = values
        return ExperimentComparisonOut(
            experiments=[ExperimentOut.model_validate(row) for row in rows],
            differing_fields=differing,
        )

    def get_experiment(self, experiment_id: str, *, owner_user_id: str | None = None, view_all: bool = True) -> ExperimentOut:
        row = self.db.scalar(
            self._visible_experiments(owner_user_id=owner_user_id, view_all=view_all)
            .where(ExperimentRun.id == experiment_id)
        )
        if row is None:
            raise NotFoundError(f"Experiment not found: {experiment_id}")
        return ExperimentOut.model_validate(row)

    def update_experiment(self, experiment_id: str, metrics: dict | None = None, artifacts: dict | None = None,
                          status: str | None = None, notes: str | None = None, *, ctx=None) -> ExperimentOut:
        row = self.db.get(ExperimentRun, experiment_id)
        if row is None:
            raise NotFoundError(f"Experiment not found: {experiment_id}")
        if ctx is not None and getattr(ctx, "user_id", None) and row.owner_user_id not in (None, ctx.user_id):
            if "OWNER" not in getattr(ctx, "permissions", frozenset()) and "ADMIN" not in getattr(ctx, "permissions", frozenset()):
                raise PermissionError("Not authorized to update another user's experiment")
        if metrics:
            row.metrics = {**(row.metrics or {}), **metrics}
        if artifacts:
            row.artifacts = {**(row.artifacts or {}), **artifacts}
        if status:
            row.status = status
            if status in {"completed", "failed"}:
                row.finished_at = utcnow()
        if notes is not None:
            row.notes = notes
        self.db.commit()
        return ExperimentOut.model_validate(row)

    # -- status / metrics -----------------------------------------------------

    def status(self) -> ColabStatus:
        workers = self.db.scalars(select(MLWorker).order_by(MLWorker.last_seen_at.desc())).all()
        jobs = self.db.scalars(select(MLJob)).all()
        jobs_by_id = {job.id: job for job in jobs}
        worker_outs = [
            self._worker_out(w, jobs_by_id.get(w.current_job_id) if w.current_job_id else None)
            for w in workers
        ]
        counts: dict[str, int] = {}
        for job in jobs:
            counts[job.status] = counts.get(job.status, 0) + 1
        now = utcnow()
        one_hour_ago = now - timedelta(hours=1)
        expired_leases = sum(
            1 for job in jobs
            if job.status in {"CLAIMED", "RUNNING"}
            and _aware(job.lease_expires_at) is not None
            and _aware(job.lease_expires_at) <= now
        )
        recent_failures = sum(
            1 for job in jobs
            if job.status == "FAILED" and _aware(job.completed_at) and _aware(job.completed_at) >= one_hour_ago
        )
        active_experiment = self.db.scalar(
            select(ExperimentRun).where(ExperimentRun.status == "running").order_by(ExperimentRun.created_at.desc())
        )
        completed_experiments = self.db.scalar(
            select(func.count()).select_from(ExperimentRun).where(ExperimentRun.status == "completed")
        ) or 0
        latest_prediction = self.db.scalar(select(func.max(MLWorker.last_prediction_at)))
        online_worker_outs = [w for w in worker_outs if w.is_online]
        return ColabStatus(
            connected=bool(online_worker_outs),
            workers=worker_outs,
            online_workers=len(online_worker_outs),
            total_workers=len(worker_outs),
            pending_jobs=counts.get("PENDING", 0),
            running_jobs=counts.get("CLAIMED", 0) + counts.get("RUNNING", 0),
            completed_jobs=counts.get("SUCCEEDED", 0),
            failed_jobs=counts.get("FAILED", 0),
            expired_leases=expired_leases,
            stuck_jobs=expired_leases,
            failed_jobs_1h=recent_failures,
            completed_experiments=int(completed_experiments),
            last_heartbeat=max((w.last_seen_at for w in worker_outs), default=None),
            last_prediction_at=_aware(latest_prediction),
            active_experiment=ExperimentOut.model_validate(active_experiment) if active_experiment else None,
            current_model=online_worker_outs[0].current_model if online_worker_outs else None,
        )

    def metrics_summary(self) -> MetricsOut:
        rows = self.db.execute(
            select(Prediction, PredictionOutcome, ModelRegistry)
            .join(PredictionOutcome, PredictionOutcome.prediction_id == Prediction.id)
            .join(ModelRegistry, ModelRegistry.id == Prediction.model_id)
        ).all()
        by_model: dict[str, list] = {}
        by_horizon: dict[int, list] = {}
        synthetic = 0
        for prediction, outcome, model in rows:
            if outcome.is_synthetic or prediction.is_synthetic:
                synthetic += 1
                continue
            record = (prediction, outcome)
            by_model.setdefault(model.name, []).append(record)
            by_horizon.setdefault(prediction.horizon_days, []).append(record)

        model_rows = []
        for name, records in by_model.items():
            y_true = [o.outcome_label for _, o in records]
            y_pred = [p.direction if p.direction in M.CLASSES else "neutral" for p, _ in records]
            probs = [
                {"bullish": p.p_bullish, "bearish": p.p_bearish, "neutral": p.p_neutral}
                for p, _ in records
            ]
            brier = M.brier_score(y_true, probs)
            ece, _ = M.expected_calibration_error(y_true, probs)
            model_rows.append(
                {
                    "model": name,
                    "evaluated": len(records),
                    "accuracy": M.accuracy(y_true, y_pred),
                    "balanced_accuracy": M.balanced_accuracy(y_true, y_pred),
                    "macro_f1": M.macro_f1(y_true, y_pred),
                    "brier_score": brier,
                    "calibration_error": ece,
                }
            )
        horizon_rows = {}
        for horizon, records in by_horizon.items():
            y_true = [o.outcome_label for _, o in records]
            y_pred = [p.direction if p.direction in M.CLASSES else "neutral" for p, _ in records]
            horizon_rows[str(horizon)] = {
                "evaluated": len(records),
                "accuracy": M.accuracy(y_true, y_pred),
                "balanced_accuracy": M.balanced_accuracy(y_true, y_pred),
            }
        pending = self.db.scalar(
            select(func.count()).select_from(Prediction).where(Prediction.status != "EVALUATED")
        )
        evaluated = sum(len(v) for v in by_model.values())
        return MetricsOut(
            by_model=model_rows,
            by_horizon=horizon_rows,
            evaluated_predictions=evaluated,
            pending_predictions=int(pending or 0),
            synthetic_evaluations=synthetic,
            generated_at=utcnow(),
            disclaimer=(
                "Metrics are computed from stored outcomes with benchmark-adjusted returns. "
                "Synthetic demo outcomes are excluded. Directional accuracy is not profitability."
            ),
        )
