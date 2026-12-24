"""Accuracy tracker and model leaderboard."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import DbSession
from app.core.security import require_api_key
from app.schemas.predictions import AccuracySummary, LeaderboardRow
from app.services.accuracy import build_accuracy_summary, build_leaderboard

router = APIRouter(prefix="/accuracy", tags=["accuracy"], dependencies=[Depends(require_api_key)])


@router.get("/summary", response_model=AccuracySummary)
def accuracy_summary(db: DbSession):
    return build_accuracy_summary(db)


@router.get("/leaderboard", response_model=list[LeaderboardRow])
def leaderboard(db: DbSession, horizon: int | None = None):
    return build_leaderboard(db, horizon=horizon)
