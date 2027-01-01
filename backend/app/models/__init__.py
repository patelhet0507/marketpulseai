"""SQLAlchemy models.

Import every model module here so Alembic autogenerate and
``Base.metadata.create_all`` see the full schema.
"""

from app.models.ai import Dataset, ExperimentRun, MLJob, MLWorker, ModelRegistry, Prediction, PredictionOutcome
from app.models.events import (
    EventCluster,
    EventEntity,
    EventEntityMention,
    EventRelationship,
    NewsEvent,
    RawDocument,
)
from app.models.operations import JobExecution, OperationalAlert, SchedulerLease
from app.models.market import (
    Exchange,
    Instrument,
    InstrumentListing,
    MarketCalendar,
    PriceBar,
    PriceDataIssue,
    PriceProviderRun,
)
from app.models.scalper import (
    InstrumentFundamentals,
    ScalperAlert,
    ScalperAlertEvent,
    ScalperSavedScreen,
)
from app.models.signals import IndexConstituent
from app.models.sources import IngestionJob, Source, SourceRun
from app.models.telegram import (
    TelegramBotConfig,
    TelegramDelivery,
    TelegramDisclaimerDelivery,
    TelegramGroupDelivery,
    TelegramIdentity,
    TelegramLink,
    TelegramLinkCode,
    TelegramMembership,
    TelegramPreference,
    TelegramVerification,
)
from app.models.user import (
    ApiToken,
    AuditLog,
    DisclaimerAcknowledgement,
    Notification,
    ProviderCredential,
    ReviewAction,
    UserSettings,
    Watchlist,
    WatchlistItem,
)

__all__ = [
    "Exchange",
    "Instrument",
    "InstrumentListing",
    "MarketCalendar",
    "PriceBar",
    "PriceDataIssue",
    "PriceProviderRun",
    "Source",
    "SourceRun",
    "IngestionJob",
    "TelegramLink",
    "TelegramLinkCode",
    "TelegramPreference",
    "TelegramDelivery",
    "TelegramBotConfig",
    "TelegramIdentity",
    "TelegramVerification",
    "TelegramMembership",
    "TelegramGroupDelivery",
    "TelegramDisclaimerDelivery",
    "DisclaimerAcknowledgement",
    "ProviderCredential",
    "RawDocument",
    "NewsEvent",
    "EventEntity",
    "EventEntityMention",
    "EventCluster",
    "EventRelationship",
    "ModelRegistry",
    "Prediction",
    "PredictionOutcome",
    "ExperimentRun",
    "Dataset",
    "MLJob",
    "MLWorker",
    "Watchlist",
    "WatchlistItem",
    "Notification",
    "UserSettings",
    "AuditLog",
    "ApiToken",
    "ReviewAction",
    "JobExecution",
    "OperationalAlert",
    "SchedulerLease",
    "ScalperSavedScreen",
    "InstrumentFundamentals",
    "ScalperAlert",
    "ScalperAlertEvent",
    "IndexConstituent",
]
