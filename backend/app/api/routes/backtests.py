"""Historical backtesting endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.core.security import require_api_key
from app.models.ai import ExperimentRun
from app.schemas.backtest import BacktestRequest, BacktestResponse
from app.schemas.ml import ExperimentOut
from app.services.backtest import BacktestService

router = APIRouter(prefix="/backtests", tags=["backtests"], dependencies=[Depends(require_api_key)])

BACKTEST_NOTEBOOK = "08_historical_backtesting.ipynb"


@router.post("", response_model=BacktestResponse)
def run_backtest(payload: BacktestRequest, db: DbSession, settings: SettingsDep):
    return BacktestService(db, settings).run(payload)


@router.get("", response_model=list[ExperimentOut])
def list_backtests(db: DbSession):
    rows = db.scalars(
        select(ExperimentRun)
        .where(ExperimentRun.notebook == BACKTEST_NOTEBOOK)
        .order_by(ExperimentRun.created_at.desc())
        .limit(100)
    ).all()
    return [ExperimentOut.model_validate(row) for row in rows]


@router.get("/{run_id}")
def get_backtest(run_id: str, db: DbSession):
    row = db.get(ExperimentRun, run_id)
    if row is None or row.notebook != BACKTEST_NOTEBOOK:
        raise HTTPException(status_code=404, detail="Backtest run not found")
    return {
        "id": row.id,
        "name": row.name,
        "status": row.status,
        "params": row.params,
        "metrics": row.metrics,
        "notes": row.notes,
        "created_at": row.created_at,
    }
