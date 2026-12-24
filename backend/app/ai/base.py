"""Model-independent inference contract.

Every model adapter receives the same context and must return a validated
AIPredictionOutput. Models are interchangeable; the prediction service never
depends on a specific implementation.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

from app.schemas.predictions import AIPredictionOutput


@dataclass
class EventContext:
    event_id: str
    headline: str
    summary: str | None
    url: str | None
    category: str
    sentiment_label: str
    sentiment_score: float
    novelty: float
    evidence_quality: float
    source_reliability: str
    published_at: datetime | None = None
    country: str | None = None


@dataclass
class InstrumentContext:
    instrument_id: str
    ticker: str
    exchange: str
    company_name: str
    sector: str | None = None


@dataclass
class ModelContext:
    event: EventContext
    instrument: InstrumentContext
    horizon_days: int = 3
    impact_prior: float = 0.3
    market_features: dict[str, Any] = field(default_factory=dict)

    def text(self) -> str:
        return f"{self.event.headline}. {self.event.summary or ''}".strip()


class InferenceModel(ABC):
    """Base class for interchangeable prediction models."""

    key: ClassVar[str] = "base"
    display_name: ClassVar[str] = "Base model"
    version: ClassVar[str] = "0"
    kind: ClassVar[str] = "baseline"
    requires: ClassVar[tuple[str, ...]] = ()

    @abstractmethod
    def is_available(self) -> tuple[bool, str]:
        """Return (available, reason). Never raise for missing optional deps."""

    @abstractmethod
    def predict(self, context: ModelContext) -> AIPredictionOutput:
        """Produce one validated structured prediction."""

    def descriptor(self) -> dict[str, Any]:
        available, reason = self.is_available()
        return {
            "key": self.key,
            "display_name": self.display_name,
            "version": self.version,
            "kind": self.kind,
            "requires": list(self.requires),
            "available": available,
            "availability_reason": reason,
        }
