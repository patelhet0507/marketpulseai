"""Research validation, evaluation and model comparison endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.deps import DbSession, SettingsDep
from app.core.security import require_api_key
from app.schemas.research import (
    LifecycleSummaryOut,
    ModelComparisonOut,
    ResearchEvaluationOut,
)
from app.services.evaluation import build_evaluation, build_lifecycle_summary
from app.services.model_comparison import build_model_comparison

router = APIRouter(prefix="/research", tags=["research"], dependencies=[Depends(require_api_key)])


@router.get("/lifecycle", response_model=LifecycleSummaryOut)
def lifecycle(db: DbSession):
    return build_lifecycle_summary(db)


@router.get("/evaluation", response_model=ResearchEvaluationOut)
def evaluation(db: DbSession, settings: SettingsDep):
    return build_evaluation(db, settings)


@router.get("/model-comparison", response_model=ModelComparisonOut)
def model_comparison(
    db: DbSession,
    settings: SettingsDep,
    horizon: int = Query(default=3, ge=1, le=5),
):
    return build_model_comparison(db, settings, horizon=horizon)
