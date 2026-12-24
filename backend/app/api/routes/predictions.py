"""Prediction centre, immutable prediction records and outcome evaluation."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.deps import DbSession, SettingsDep
from app.core.security import AuthContext, require_api_key
from app.db.base import utcnow
from app.models.ai import Prediction
from app.schemas.common import Page
from app.schemas.predictions import EvaluateRequest, InvalidateRequest, OutcomeOut, PredictionOut
from app.schemas.research import LifecycleSummaryOut, MaturityStatsOut
from app.services.audit import record_audit
from app.services.evaluation import build_lifecycle_summary
from app.services.lifecycle import LifecycleService
from app.services.maturity import MaturityEngine
from app.services.outcomes import OutcomeService
from app.services.serializers import fetch_prediction_outs, query_predictions_page

router = APIRouter(prefix="/predictions", tags=["predictions"], dependencies=[Depends(require_api_key)])


@router.get("", response_model=Page[PredictionOut])
def list_predictions(
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    event_id: str | None = None,
    instrument_id: str | None = None,
    model_id: str | None = None,
    horizon: int | None = Query(default=None, ge=1, le=5),
    direction: str | None = None,
    impact: str | None = None,
    status: str | None = None,
):
    items, total = query_predictions_page(
        db,
        limit=limit,
        offset=offset,
        event_id=event_id,
        instrument_id=instrument_id,
        model_id=model_id,
        horizon=horizon,
        direction=direction,
        impact=impact,
        status=status,
    )
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.post("/evaluate-pending")
def evaluate_pending(
    db: DbSession,
    settings: SettingsDep,
    allow_synthetic: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
):
    result = OutcomeService(db, settings).evaluate_pending(
        limit=limit, allow_synthetic=allow_synthetic
    )
    return result


@router.post("/maturity/run", response_model=MaturityStatsOut)
def run_maturity_engine(
    db: DbSession,
    settings: SettingsDep,
    limit: int = Query(default=500, ge=1, le=5000),
):
    stats = MaturityEngine(db, settings).run(limit=limit)
    return MaturityStatsOut(**stats.as_dict(), generated_at=utcnow())


@router.get("/lifecycle/summary", response_model=LifecycleSummaryOut)
def lifecycle_summary(db: DbSession):
    return build_lifecycle_summary(db)


@router.post("/{prediction_id}/invalidate", response_model=PredictionOut)
def invalidate_prediction(
    prediction_id: str,
    payload: InvalidateRequest,
    db: DbSession,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    prediction = db.get(Prediction, prediction_id)
    if prediction is None:
        raise HTTPException(status_code=404, detail="Prediction not found")
    LifecycleService(db).invalidate(
        prediction,
        payload.reason,
        actor=ctx.kind,
        ip_address=request.client.host if request.client else None,
    )
    items = fetch_prediction_outs(db, [prediction.id])
    return items[0]


@router.get("/{prediction_id}", response_model=PredictionOut)
def get_prediction(prediction_id: str, db: DbSession):
    prediction = db.get(Prediction, prediction_id)
    if prediction is None:
        raise HTTPException(status_code=404, detail="Prediction not found")
    items = fetch_prediction_outs(db, [prediction.id])
    if not items:
        raise HTTPException(status_code=404, detail="Prediction not found")
    return items[0]


@router.post("/{prediction_id}/evaluate", response_model=OutcomeOut)
def evaluate_prediction(
    prediction_id: str,
    payload: EvaluateRequest,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    prediction = db.get(Prediction, prediction_id)
    if prediction is None:
        raise HTTPException(status_code=404, detail="Prediction not found")
    outcome = OutcomeService(db, settings).evaluate_prediction(
        prediction, allow_synthetic=payload.allow_synthetic
    )
    record_audit(
        db,
        actor=ctx.kind,
        action="prediction.evaluate",
        entity_type="prediction",
        entity_id=prediction.id,
        detail={"outcome_id": outcome.id, "label": outcome.outcome_label, "synthetic": outcome.is_synthetic},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    return OutcomeOut.model_validate(outcome)
