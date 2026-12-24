"""Aggregated overview dashboard endpoint."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from app.ai.registry import get_inference_model
from app.api.deps import DbSession, SettingsDep
from app.core.config import Settings
from app.core.security import require_api_key
from app.db.base import utcnow
from app.models.ai import ModelRegistry, Prediction, PredictionOutcome
from app.models.events import EventEntity, NewsEvent
from app.models.market import Exchange, Instrument
from app.models.sources import Source, SourceRun
from app.schemas.common import DataMode
from app.schemas.overview import (
    ActiveModelOut,
    DataQualityOut,
    OverviewOut,
    SourceUpdateOut,
    StatusCountOut,
    StockAffectedOut,
)
from app.services.accuracy import build_leaderboard
from app.services.colab import ColabService
from app.services.market_quality import market_quality_summary
from app.services.market_snapshot import compute_market_indices
from app.services.provider_health import build_connector_health
from app.services.serializers import query_predictions_page, serialize_events

router = APIRouter(tags=["overview"], dependencies=[Depends(require_api_key)])


def _mode(flags: list[bool]) -> DataMode:
    if not flags:
        return "live"
    synthetic = sum(1 for f in flags if f)
    if synthetic == 0:
        return "live"
    return "demo" if synthetic == len(flags) else "mixed"


def _active_models(db: DbSession, settings: Settings) -> list[ActiveModelOut]:
    rows = db.scalars(
        select(ModelRegistry).where(ModelRegistry.is_active.is_(True)).order_by(ModelRegistry.created_at.desc())
    ).all()
    output: list[ActiveModelOut] = []
    for row in rows:
        key = row.inference_key
        available, reason = False, "No live inference adapter registered"
        if key:
            try:
                adapter = get_inference_model(key)
                available, reason = adapter.is_available()
            except Exception as exc:
                reason = str(exc)
        output.append(
            ActiveModelOut(
                model_id=row.id,
                name=row.name,
                version=row.version,
                kind=row.kind,
                adapter_key=key,
                available=available,
                availability_reason=reason,
            )
        )
    return output


@router.get("/overview", response_model=OverviewOut)
def overview(db: DbSession, settings: SettingsDep):
    now = utcnow()
    since_48h = now - timedelta(hours=48)
    since_7d = now - timedelta(days=7)
    since_24h = now - timedelta(hours=24)

    important = db.scalars(
        select(NewsEvent)
        .where(NewsEvent.published_at >= since_48h)
        .order_by(NewsEvent.published_at.desc())
        .limit(8)
    ).all()
    important_outs = serialize_events(db, list(important))

    direction_counts = dict(
        db.execute(
            select(Prediction.direction, func.count())
            .where(Prediction.predicted_at >= since_7d)
            .group_by(Prediction.direction)
        ).all()
    )

    high_impact, _ = query_predictions_page(db, limit=4, impact="critical")
    more_high, _ = query_predictions_page(db, limit=4, impact="high")
    seen: set[str] = set()
    high_impact_predictions = []
    for item in high_impact + more_high:
        if item.id in seen:
            continue
        seen.add(item.id)
        high_impact_predictions.append(item)
        if len(high_impact_predictions) >= 5:
            break

    top_rows = db.execute(
        select(Prediction.instrument_id, func.count(), func.max(Prediction.predicted_at))
        .where(Prediction.predicted_at >= since_7d)
        .group_by(Prediction.instrument_id)
        .order_by(func.count().desc())
        .limit(8)
    ).all()
    top_stocks: list[StockAffectedOut] = []
    for instrument_id, count, _ in top_rows:
        instrument = db.get(Instrument, instrument_id)
        if instrument is None:
            continue
        exchange = db.get(Exchange, instrument.exchange_id)
        latest = db.scalar(
            select(Prediction)
            .where(Prediction.instrument_id == instrument_id)
            .order_by(Prediction.predicted_at.desc())
            .limit(1)
        )
        max_impact = db.scalar(
            select(Prediction.impact_category)
            .where(Prediction.instrument_id == instrument_id)
            .order_by(Prediction.predicted_at.desc())
            .limit(1)
        )
        top_stocks.append(
            StockAffectedOut(
                instrument_id=instrument_id,
                ticker=instrument.ticker,
                company_name=instrument.name,
                exchange=exchange.code if exchange else "?",
                prediction_count=int(count),
                latest_direction=latest.direction if latest else "uncertain",
                max_impact=max_impact or "low",
            )
        )

    source_rows = db.scalars(
        select(Source).order_by(Source.last_success_at.desc().nullslast(), Source.name).limit(6)
    ).all()
    source_updates = [
        SourceUpdateOut(
            source_id=row.id,
            name=row.name,
            category=row.category,
            last_success_at=row.last_success_at,
            last_error=row.last_error,
        )
        for row in source_rows
    ]

    events_24h = db.scalar(
        select(func.count()).select_from(NewsEvent).where(NewsEvent.published_at >= since_24h)
    ) or 0
    predictions_24h = db.scalar(
        select(func.count()).select_from(Prediction).where(Prediction.predicted_at >= since_24h)
    ) or 0
    evaluated = db.scalar(select(func.count()).select_from(PredictionOutcome)) or 0
    enabled_sources = db.scalar(select(func.count()).select_from(Source).where(Source.enabled.is_(True))) or 0
    instruments = db.scalar(select(func.count()).select_from(Instrument)) or 0

    synthetic_flags = [e.is_synthetic for e in important_outs] + [p.is_synthetic for p in high_impact_predictions]
    data_mode = _mode(synthetic_flags)

    # ---- Data-foundation indicators (all from the database) --------------
    real_events = db.scalar(
        select(func.count()).select_from(NewsEvent).where(NewsEvent.is_synthetic.is_(False))
    ) or 0
    demo_events = db.scalar(
        select(func.count()).select_from(NewsEvent).where(NewsEvent.is_synthetic.is_(True))
    ) or 0
    verified_mappings = db.scalar(
        select(func.count())
        .select_from(EventEntity)
        .where(EventEntity.mapping_class != "UNVERIFIED", EventEntity.confidence >= 0.6)
    ) or 0
    unverified_mappings = db.scalar(
        select(func.count())
        .select_from(EventEntity)
        .where((EventEntity.mapping_class == "UNVERIFIED") | (EventEntity.confidence < 0.6))
    ) or 0
    quality = market_quality_summary(db, settings)
    provider = build_connector_health(db, settings)

    failed_ingestions = db.scalar(
        select(func.count())
        .select_from(SourceRun)
        .where(
            SourceRun.started_at >= since_24h,
            SourceRun.outcome.in_(("FAILED", "TIMEOUT", "MALFORMED", "RATE_LIMITED")),
        )
    ) or 0
    latest_success = db.scalar(
        select(func.max(SourceRun.finished_at)).where(SourceRun.outcome == "SUCCESS")
    )
    source_rows = db.scalars(select(Source)).all()
    delayed_sources = sum(
        1
        for source in source_rows
        if (source.capabilities or {}).get("delayed") and not (source.capabilities or {}).get("realtime")
    )
    coverage = (
        round(quality.instruments_with_data / quality.instruments_total * 100, 2)
        if quality.instruments_total
        else None
    )
    data_quality = DataQualityOut(
        real_events=int(real_events),
        demo_events=int(demo_events),
        verified_mappings=int(verified_mappings),
        unverified_mappings=int(unverified_mappings),
        instruments_total=quality.instruments_total,
        instruments_with_prices=quality.instruments_with_data,
        instrument_coverage_pct=coverage,
        fresh_instruments=quality.instruments_with_data - quality.instruments_stale,
        stale_instruments=quality.instruments_stale,
        no_price_instruments=quality.instruments_no_data,
        latest_price_at=quality.latest_bar_at,
        provider_health={
            "healthy": provider.active_connectors,
            "failing": provider.failed_connectors,
            "rate_limited": provider.rate_limited_connectors,
            "backoff": provider.backoff_connectors,
            "unconfigured_or_disabled": provider.disabled_connectors,
        },
        failed_ingestions_24h=int(failed_ingestions),
        latest_successful_ingestion=latest_success,
        delayed_sources=delayed_sources,
        unavailable_sources=provider.sources_unavailable,
        restricted_sources=provider.sources_restricted,
        not_configured_sources=provider.sources_not_configured,
        statuses=[
            StatusCountOut(label="REAL DATA", count=int(real_events)),
            StatusCountOut(label="DEMO DATA", count=int(demo_events)),
            StatusCountOut(label="UNVERIFIED", count=int(unverified_mappings)),
            StatusCountOut(label="STALE", count=quality.instruments_stale),
            StatusCountOut(label="NOT_CONFIGURED", count=provider.sources_not_configured),
            StatusCountOut(label="UNAVAILABLE", count=provider.sources_unavailable + provider.sources_restricted),
        ],
    )

    warnings: list[str] = []
    if settings.demo_mode:
        warnings.append("Demo mode is enabled. Synthetic data is clearly labelled and excluded from real evaluation.")
    if enabled_sources == 0:
        warnings.append("No sources are enabled. Configure sources before expecting live data.")
    if predictions_24h == 0:
        warnings.append("No predictions in the last 24 hours. Run ingestion or predict an event manually.")

    return OverviewOut(
        generated_at=now,
        data_mode=data_mode,
        indices=compute_market_indices(db),
        important_events=important_outs,
        direction_counts={str(k): int(v) for k, v in direction_counts.items()},
        high_impact_predictions=high_impact_predictions,
        top_affected_stocks=top_stocks,
        latest_source_updates=source_updates,
        model_performance=build_leaderboard(db)[:6],
        active_models=_active_models(db, settings),
        colab=ColabService(db, settings).status(),
        data_quality=data_quality,
        counts={
            "events_24h": int(events_24h),
            "predictions_24h": int(predictions_24h),
            "evaluated_predictions": int(evaluated),
            "enabled_sources": int(enabled_sources),
            "instruments": int(instruments),
        },
        warnings=warnings,
    )
