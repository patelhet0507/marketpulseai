"""Google Colab / research-worker API.

Auth model:
- Dashboard endpoints use user sessions or application API keys.
- Worker endpoints use a scoped experiment bearer token (never shipped to the
  frontend). Hashed worker tokens are bound to a worker identity; leases and
  job ownership are validated server-side.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.ai.registry import list_inference_models
from app.api.deps import DbSession, PaginationDep, SettingsDep
from app.core.rbac import Permission, require_permission
from app.core.security import (
    AuthContext,
    require_api_key,
    require_experiment_token,
    require_scope,
)
from app.schemas.ml import (
    ColabStatus,
    ExperimentComparisonOut,
    ExperimentCreate,
    ExperimentOut,
    ExperimentUpdate,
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
from app.services.audit import audit_request
from app.services.colab import ColabService
from app.services.reliability import JobReliabilityService

router = APIRouter(prefix="/ml", tags=["ml"])


def _view_all_experiments(ctx: AuthContext) -> bool:
    # OWNER and ADMIN have users:manage; other roles see own + shared legacy runs.
    return "users:manage" in ctx.permissions


# -- worker endpoints (experiment token) --------------------------------------


@router.get("/jobs/next", response_model=MLJobOut | None)
def claim_next_job(
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    worker_id: str = Query(min_length=1, max_length=128),
    lease_seconds: int = Query(default=900, ge=60, le=24 * 3600),
    ctx: AuthContext = Depends(require_experiment_token),
):
    require_scope(ctx, "ml:read")
    job = ColabService(db, settings).claim_next(MLJobClaimRequest(worker_id=worker_id, lease_seconds=lease_seconds), ctx=ctx)
    if job is not None:
        audit_request(
            db, request, actor=ctx.actor, action="ml.job.claim", outcome="SUCCESS",
            entity_type="ml_job", entity_id=job.id,
            detail={"worker_id": worker_id, "lease_seconds": lease_seconds},
            actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
    return job


@router.post("/jobs/{job_id}/result", response_model=MLResultAck)
async def submit_job_result(
    job_id: str, payload: MLResultSubmission, request: Request,
    db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_experiment_token),
):
    require_scope(ctx, "ml:write")
    ack = ColabService(db, settings).submit_result(job_id, payload, ctx=ctx)
    await JobReliabilityService(db, settings).run_job(
        "colab_result", lambda: {"records_processed": ack.accepted_predictions,
                                 "records_rejected": ack.rejected_predictions},
        job_id=job_id, job_type="colab", provider=payload.worker_id,
        idempotency_key=f"colab-result:{job_id}:{ack.idempotent_replay}",
        allow_concurrent=True, record_audit_entry=False,
    )
    audit_request(
        db, request, actor=ctx.actor, action="ml.job.result", outcome="SUCCESS",
        entity_type="ml_job", entity_id=job_id,
        detail={"status": ack.status, "accepted": ack.accepted_predictions, "rejected": ack.rejected_predictions,
                "idempotent_replay": ack.idempotent_replay},
        actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    return ack


@router.post("/heartbeat", response_model=WorkerOut)
def worker_heartbeat(
    payload: MLJobHeartbeat, request: Request, db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_experiment_token),
):
    require_scope(ctx, "ml:read")
    return ColabService(db, settings).heartbeat(payload, ctx=ctx)


@router.post("/models/register", response_model=ModelOut)
def register_model(
    payload: ModelRegistration, request: Request, db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_experiment_token),
):
    require_scope(ctx, "ml:write")
    result = ColabService(db, settings).register_model(payload)
    audit_request(
        db, request, actor=ctx.actor, action="ml.model.register", outcome="SUCCESS",
        entity_type="model_registry", entity_id=result.id,
        detail={"name": result.name, "version": result.version},
        actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    return result


@router.post("/experiments", response_model=ExperimentOut)
def create_experiment(
    payload: ExperimentCreate, request: Request, db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_experiment_token),
):
    require_scope(ctx, "ml:write")
    result = ColabService(db, settings).create_experiment(payload, owner_user_id=ctx.user_id)
    audit_request(
        db, request, actor=ctx.actor, action="ml.experiment.create", outcome="SUCCESS",
        entity_type="experiment_run", entity_id=result.id, detail={"name": result.name},
        actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    return result


@router.patch("/experiments/{experiment_id}", response_model=ExperimentOut)
def update_experiment(
    experiment_id: str, payload: ExperimentUpdate, request: Request,
    db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_experiment_token),
):
    require_scope(ctx, "ml:write")
    try:
        return ColabService(db, settings).update_experiment(
            experiment_id,
            metrics=payload.metrics,
            artifacts=payload.artifacts,
            status=payload.status,
            notes=payload.notes,
            ctx=ctx,
        )
    except PermissionError as exc:
        audit_request(
            db, request, actor=ctx.actor, action="ml.experiment.update", outcome="DENIED",
            entity_type="experiment_run", entity_id=experiment_id,
            actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
        raise HTTPException(status_code=403, detail=str(exc)) from exc


# -- dashboard endpoints (user session / app key) -----------------------------


@router.post("/jobs", response_model=MLJobOut, dependencies=[Depends(require_api_key)])
def create_job(
    payload: MLJobCreate, db: DbSession, settings: SettingsDep, request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.EXPERIMENTS_MANAGE)
    job = ColabService(db, settings).create_job(payload, owner_user_id=ctx.user_id)
    audit_request(
        db, request, actor=ctx.actor, action="ml.job.create", outcome="SUCCESS",
        entity_type="ml_job", entity_id=job.id, detail={"kind": payload.kind},
        actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    return job


@router.get("/jobs", response_model=list[MLJobOut], dependencies=[Depends(require_api_key)])
def list_jobs(db: DbSession, settings: SettingsDep, pagination: PaginationDep, status: str | None = None):
    return ColabService(db, settings).list_jobs(
        status=status, limit=pagination.limit, offset=pagination.offset
    )


@router.get("/status", response_model=ColabStatus, dependencies=[Depends(require_api_key)])
def colab_status(db: DbSession, settings: SettingsDep):
    return ColabService(db, settings).status()


@router.get("/models", response_model=list[ModelOut], dependencies=[Depends(require_api_key)])
def list_models(db: DbSession, settings: SettingsDep):
    return ColabService(db, settings).list_models()


@router.get("/metrics", response_model=MetricsOut, dependencies=[Depends(require_api_key)])
def metrics(db: DbSession, settings: SettingsDep):
    return ColabService(db, settings).metrics_summary()


@router.get("/experiments", response_model=list[ExperimentOut], dependencies=[Depends(require_api_key)])
def list_experiments(
    db: DbSession, settings: SettingsDep, pagination: PaginationDep,
    ctx: AuthContext = Depends(require_api_key), status: str | None = None,
):
    return ColabService(db, settings).list_experiments(
        limit=pagination.limit, offset=pagination.offset, status=status,
        owner_user_id=ctx.user_id, view_all=_view_all_experiments(ctx),
    )


@router.get("/experiments/compare", response_model=ExperimentComparisonOut, dependencies=[Depends(require_api_key)])
def compare_experiments(
    db: DbSession, settings: SettingsDep, ctx: AuthContext = Depends(require_api_key),
    ids: list[str] = Query(description="Experiment ids; repeat the parameter (2-10 values)"),
):
    return ColabService(db, settings).compare_experiments(
        ids, owner_user_id=ctx.user_id, view_all=_view_all_experiments(ctx)
    )


@router.get("/experiments/{experiment_id}", response_model=ExperimentOut, dependencies=[Depends(require_api_key)])
def get_experiment(
    experiment_id: str, db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    return ColabService(db, settings).get_experiment(
        experiment_id, owner_user_id=ctx.user_id, view_all=_view_all_experiments(ctx)
    )


@router.post("/experiments/{experiment_id}/export-mlflow", dependencies=[Depends(require_api_key)])
def export_experiment_mlflow(
    experiment_id: str, db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    from app.models.ai import ExperimentRun
    from app.services.experiment_tracking import export_experiment_to_mlflow

    row = db.scalar(
        ColabService(db, settings)._visible_experiments(
            owner_user_id=ctx.user_id, view_all=_view_all_experiments(ctx)
        ).where(ExperimentRun.id == experiment_id)
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Experiment not found")
    return export_experiment_to_mlflow(row)


@router.get("/adapters", dependencies=[Depends(require_api_key)])
def list_adapters():
    return {
        "adapters": list_inference_models(),
        "note": (
            "Availability is checked at runtime. Heavy adapters require requirements-ml.txt "
            "and model artifacts; they are never simulated."
        ),
    }
