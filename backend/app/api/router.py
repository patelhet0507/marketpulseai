"""Aggregate API router."""

from fastapi import APIRouter

from app.api.routes import (
    accuracy,
    alerts,
    angelone,
    auth,
    backtests,
    credentials,
    data_quality,
    events,
    health,
    markets,
    ml,
    overview,
    predictions,
    research,
    review,
    scalper,
    signals,
    sources,
    telegram,
    user,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(health.router)
api_router.include_router(alerts.router)
api_router.include_router(alerts.jobs_router)
api_router.include_router(overview.router)
api_router.include_router(events.router)
api_router.include_router(markets.router)
api_router.include_router(angelone.router)
api_router.include_router(data_quality.router)
api_router.include_router(review.router)
api_router.include_router(research.router)
api_router.include_router(predictions.router)
api_router.include_router(accuracy.router)
api_router.include_router(backtests.router)
api_router.include_router(ml.router)
api_router.include_router(sources.router)
api_router.include_router(sources.ingestion_router)
api_router.include_router(telegram.router)
api_router.include_router(credentials.router)
api_router.include_router(user.router)
api_router.include_router(scalper.router)
api_router.include_router(signals.router)
