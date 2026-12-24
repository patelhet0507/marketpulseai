"""Prediction orchestration: build contexts, invoke interchangeable models,
persist immutable predictions, and serialize them for the API."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.base import EventContext, InstrumentContext, ModelContext
from app.ai.registry import MODEL_FACTORIES, get_inference_model
from app.core.config import Settings
from app.core.errors import ModelUnavailable
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.ai import ModelRegistry, Prediction, PredictionOutcome
from app.models.events import EventEntity, NewsEvent
from app.models.market import Exchange, Instrument, PriceBar
from app.models.sources import Source
from app.schemas.predictions import AIPredictionOutput, OutcomeOut, PredictionOut

logger = get_logger(__name__)

HORIZONS = (1, 3, 5)


@dataclass
class PredictionRunResult:
    created: list[Prediction] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _input_hash(event: NewsEvent, instrument_id: str, model_id: str, horizon: int) -> str:
    basis = f"{event.id}|{event.content_hash}|{instrument_id}|{model_id}|{horizon}"
    return hashlib.sha256(basis.encode()).hexdigest()


def compute_market_features(db: Session, instrument_id: str) -> dict:
    bars = db.scalars(
        select(PriceBar)
        .where(PriceBar.instrument_id == instrument_id, PriceBar.interval == "1d")
        .order_by(PriceBar.timestamp.desc())
        .limit(60)
    ).all()
    if len(bars) < 10:
        return {}
    closes = [b.close for b in reversed(bars)]
    returns = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes)) if closes[i - 1]]
    vol_20 = None
    if len(returns) >= 20:
        recent = returns[-20:]
        mean = sum(recent) / len(recent)
        variance = sum((r - mean) ** 2 for r in recent) / len(recent)
        vol_20 = math.sqrt(variance) * math.sqrt(252)
    ma20 = sum(closes[-20:]) / min(len(closes), 20)
    return {
        "last_close": round(closes[-1], 4),
        "return_5d": round(closes[-1] / closes[-6] - 1, 5) if len(closes) >= 6 else None,
        "volatility_20d_annualized": round(vol_20, 5) if vol_20 is not None else None,
        "distance_from_ma20": round(closes[-1] / ma20 - 1, 5) if ma20 else None,
        "bars_used": len(bars),
        "includes_synthetic_prices": any(b.is_synthetic for b in bars),
        "price_source": bars[0].source,
        "last_price_at": bars[0].timestamp.isoformat() if bars[0].timestamp else None,
    }


class PredictionService:
    def __init__(self, db: Session, settings: Settings):
        self.db = db
        self.settings = settings

    # -- model registry ------------------------------------------------------

    def ensure_model_row(self, adapter_key: str) -> ModelRegistry:
        existing = self.db.scalar(
            select(ModelRegistry).where(ModelRegistry.inference_key == adapter_key)
        )
        if existing is not None:
            return existing

        meta = _adapter_metadata(adapter_key)
        row = ModelRegistry(
            name=meta["name"],
            version=meta["version"],
            kind=meta["kind"],
            inference_key=adapter_key,
            provider=meta["provider"],
            description=meta["description"],
            weights_uri=meta.get("weights_uri"),
            weights_license=meta.get("weights_license"),
            training_dataset_license=meta.get("training_dataset_license"),
            config={"inference_key": adapter_key, **meta.get("config", {})},
            metrics={},
            is_active=True,
            registered_by="system",
        )
        self.db.add(row)
        self.db.flush()
        return row

    def ensure_baseline(self) -> ModelRegistry:
        return self.ensure_model_row("baseline")

    # -- prediction ----------------------------------------------------------

    def _context(
        self,
        event: NewsEvent,
        source: Source | None,
        entity: EventEntity,
        instrument: Instrument,
        exchange_code: str,
        horizon: int,
    ) -> ModelContext:
        meta = event.meta or {}
        return ModelContext(
            event=EventContext(
                event_id=event.id,
                headline=event.headline,
                summary=event.summary,
                url=event.url,
                category=event.event_category,
                sentiment_label=event.sentiment,
                sentiment_score=float(meta.get("sentiment_score", 0.0)),
                novelty=float(event.novelty_score),
                evidence_quality=float(event.evidence_quality),
                source_reliability=source.reliability_level if source else "B",
                published_at=event.published_at,
                country=event.country,
            ),
            instrument=InstrumentContext(
                instrument_id=instrument.id,
                ticker=instrument.ticker,
                exchange=exchange_code,
                company_name=instrument.name,
                sector=instrument.sector,
            ),
            horizon_days=horizon,
            impact_prior=float(meta.get("impact_prior", 0.3)),
            market_features=compute_market_features(self.db, instrument.id),
        )

    def predict_event(
        self,
        event: NewsEvent,
        *,
        horizon_days: int = 3,
        model_keys: list[str] | None = None,
        instrument_ids: list[str] | None = None,
    ) -> PredictionRunResult:
        result = PredictionRunResult()
        if horizon_days not in HORIZONS:
            raise ModelUnavailable(f"Unsupported horizon: {horizon_days}")

        source = self.db.get(Source, event.source_id)
        entities = self.db.scalars(
            select(EventEntity).where(EventEntity.event_id == event.id)
        ).all()
        if instrument_ids:
            entities = [e for e in entities if e.instrument_id in instrument_ids]
        # A mention is not an impact: only direct/market-wide mappings, or a
        # well-evidenced indirect mapping, are scored.
        entities = [
            e
            for e in entities
            if e.mapping_class in {"DIRECT", "MARKET_WIDE"}
            or (e.mapping_class == "INDIRECT" and e.relevance >= 0.70)
        ]

        MACRO_CATEGORIES = {
            "interest_rate_change", "inflation", "macro_release", "geopolitical",
            "commodity_shock", "institutional_investment", "tariffs",
        }

        if model_keys:
            models = [self.ensure_model_row(key) for key in model_keys]
        else:
            models = self.db.scalars(
                select(ModelRegistry).where(ModelRegistry.is_active.is_(True))
            ).all()
            if not models:
                models = [self.ensure_baseline()]

        for entity in entities:
            instrument = self.db.get(Instrument, entity.instrument_id)
            if instrument is None:
                continue
            is_index = bool((instrument.meta or {}).get("is_index") or (instrument.meta or {}).get("is_benchmark"))
            if is_index and event.event_category not in MACRO_CATEGORIES:
                result.skipped.append(
                    {
                        "model": "all",
                        "reason": f"index instrument {instrument.ticker} is not targeted by company-specific event",
                    }
                )
                continue
            exchange = self.db.get(Exchange, instrument.exchange_id)
            exchange_code = exchange.code if exchange else "UNKNOWN"
            context = self._context(event, source, entity, instrument, exchange_code, horizon_days)

            for model_row in models:
                adapter_key = (model_row.config or {}).get("inference_key")
                if not adapter_key:
                    result.skipped.append(
                        {"model": model_row.name, "reason": "no inference_key configured"}
                    )
                    continue
                existing = self.db.scalar(
                    select(Prediction).where(
                        Prediction.event_id == event.id,
                        Prediction.instrument_id == instrument.id,
                        Prediction.model_id == model_row.id,
                        Prediction.horizon_days == horizon_days,
                    )
                )
                if existing is not None:
                    result.skipped.append(
                        {"model": model_row.name, "reason": "prediction already exists (immutable)"}
                    )
                    continue
                try:
                    adapter = get_inference_model(adapter_key)
                    available, reason = adapter.is_available()
                    if not available:
                        result.skipped.append({"model": model_row.name, "reason": reason})
                        continue
                    output: AIPredictionOutput = adapter.predict(context)
                except ModelUnavailable as exc:
                    result.skipped.append({"model": model_row.name, "reason": str(exc)})
                    continue
                except Exception as exc:  # a model failure must not corrupt the event
                    logger.warning("Prediction failed for model %s: %s", model_row.name, exc)
                    result.errors.append(f"{model_row.name}: {exc}")
                    continue

                # Identity fields are server-authoritative.
                output.ticker = instrument.ticker
                output.exchange = exchange_code
                output.company_name = instrument.name
                output.horizon_days = horizon_days  # type: ignore[assignment]

                now = datetime.now(timezone.utc)
                event_time = event.published_at
                if event_time is not None and event_time.tzinfo is None:
                    event_time = event_time.replace(tzinfo=timezone.utc)
                expires_at = (
                    event_time + timedelta(days=self.settings.prediction_expiry_days)
                    if event_time is not None
                    else now + timedelta(days=self.settings.prediction_expiry_days)
                )
                data_snapshot = {
                    "event_published_at": event_time.isoformat() if event_time else None,
                    "event_first_seen_at": event.first_seen_at.isoformat() if event.first_seen_at else None,
                    "prediction_created_at": now.isoformat(),
                    "horizon_days": horizon_days,
                    "source_reliability": source.reliability_level if source else None,
                    "market_features": context.market_features,
                    "entity_role": entity.role,
                    "entity_relevance": entity.relevance,
                    "notes": [
                        "Only data available at prediction time is stored here.",
                        "Future prices are never read when creating a prediction.",
                    ],
                }

                prediction = Prediction(
                    event_id=event.id,
                    instrument_id=instrument.id,
                    model_id=model_row.id,
                    horizon_days=horizon_days,
                    direction=output.direction,
                    impact_category=output.impact_category,
                    sentiment=output.sentiment,
                    p_bullish=output.probabilities.bullish,
                    p_bearish=output.probabilities.bearish,
                    p_neutral=output.probabilities.neutral,
                    expected_abnormal_return=output.expected_abnormal_return,
                    confidence=output.model_confidence,
                    is_calibrated=output.is_calibrated,
                    evidence_quality=output.evidence_quality,
                    novelty=output.event_novelty,
                    explanation=output.explanation,
                    risk_factors=output.risk_factors,
                    missing_information=output.missing_information,
                    source_urls=output.source_urls,
                    features={
                        "market": context.market_features,
                        "entity_role": entity.role,
                        "entity_relevance": entity.relevance,
                        "adapter_key": adapter_key,
                    },
                    input_hash=_input_hash(event, instrument.id, model_row.id, horizon_days),
                    status="PREDICTED",
                    predicted_at=now,
                    expires_at=expires_at,
                    data_snapshot=data_snapshot,
                    is_synthetic=event.is_synthetic,
                )
                self.db.add(prediction)
                self.db.flush()
                result.created.append(prediction)
        if result.created:
            from app.services.notifications import NotificationService

            NotificationService(self.db, self.settings).on_event_created(event, result.created)
        return result


def _adapter_metadata(adapter_key: str) -> dict:
    base = {
        "name": f"{adapter_key}-model",
        "version": "1.0.0",
        "kind": adapter_key,
        "provider": "local",
        "description": "Inference adapter registered on demand.",
        "weights_license": "n/a",
        "training_dataset_license": "n/a",
    }
    if adapter_key == "baseline":
        base.update(
            {
                "name": "baseline-heuristic",
                "kind": "baseline",
                "provider": "marketpulse",
                "description": "Deterministic lexicon + event-category prior. Uncalibrated reference model.",
                "weights_license": "n/a (rule-based, no weights)",
                "training_dataset_license": "n/a (no training data)",
            }
        )
    elif adapter_key == "finbert":
        base.update(
            {
                "name": "finbert-sentiment",
                "kind": "finbert",
                "provider": "huggingface",
                "description": "FinBERT sentiment mapped to directional scores.",
                "weights_uri": "configured via FINBERT_MODEL_NAME",
                "weights_license": "UNVERIFIED - check the model card before use",
                "training_dataset_license": "UNVERIFIED - check the model card before use",
            }
        )
    elif adapter_key == "qwen":
        base.update(
            {
                "name": "qwen-structured-extraction",
                "kind": "qwen",
                "provider": "huggingface",
                "description": "Qwen instruct model producing validated JSON event analysis.",
                "weights_uri": "configured via QWEN_MODEL_NAME",
                "weights_license": "UNVERIFIED - check the model card before use",
                "training_dataset_license": "UNVERIFIED - check the model card before use",
            }
        )
    elif adapter_key == "deberta":
        base.update(
            {
                "name": "deberta-financial-events",
                "kind": "deberta",
                "provider": "local artifact",
                "description": "Fine-tuned event classifier; direction from transparent baseline mapping.",
                "weights_uri": "DEBERTA_MODEL_PATH",
                "weights_license": "UNVERIFIED - record before distribution",
                "training_dataset_license": "UNVERIFIED - record dataset licence",
            }
        )
    elif adapter_key == "xgboost":
        base.update(
            {
                "name": "xgboost-market-impact",
                "kind": "xgboost",
                "provider": "local artifact",
                "description": "Tree ensemble over text-derived and market features.",
                "weights_uri": "XGBOOST_MODEL_DIR",
                "weights_license": "n/a (trained by user)",
                "training_dataset_license": "record dataset licence",
            }
        )
    elif adapter_key == "ensemble":
        base.update(
            {
                "name": "hybrid-ensemble",
                "kind": "ensemble",
                "provider": "marketpulse",
                "description": "Average of available model distributions. Uncalibrated by default.",
            }
        )
    return base


def prediction_to_out(
    prediction: Prediction,
    *,
    model: ModelRegistry | None = None,
    instrument: Instrument | None = None,
    exchange: Exchange | None = None,
    event: NewsEvent | None = None,
    outcome: PredictionOutcome | None = None,
) -> PredictionOut:
    out = PredictionOut.model_validate(prediction)
    if model:
        out.model_name = model.name
        out.model_version = model.version
    if instrument:
        out.ticker = instrument.ticker
        out.company_name = instrument.name
    if exchange:
        out.exchange = exchange.code
    if event:
        out.headline = event.headline
    if outcome:
        out.outcome = OutcomeOut.model_validate(outcome)
        out.outcome.benchmark_ticker = (outcome.notes or {}).get("benchmark")
    return out
