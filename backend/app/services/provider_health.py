"""Consistent provider-health assessment.

Availability (configuration) is derived separately from recent outcomes:
- AVAILABLE: configured and enabled.
- NOT_CONFIGURED: required credential/endpoint is missing.
- RESTRICTED: access is technically possible only with an authorized licence/session.
- UNAVAILABLE: no authorized integration exists.
- DISABLED: source disabled by the operator.

Health status (runtime) is derived from stored runs, outcomes, backoff and
freshness. A recent HTTP 200 poll that actually received records counts as
healthy even when every record was a duplicate/outside the window (outcome
EMPTY/NO_NEW_DATA) — low-frequency feeds behave that way most polls. A 200
poll that received nothing at all remains degraded.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.events import NewsEvent, RawDocument
from app.models.sources import Source, SourceRun
from app.schemas.events import ConnectorHealthSummary, SourceHealth
from app.services.provider_config import validate_sec_user_agent

STALE_AFTER = timedelta(hours=24)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def availability_for(source: Source, settings: Settings) -> tuple[str, str]:
    """Intrinsic provider availability, independent of the enabled toggle.

    ``enabled`` is reported separately (and drives the runtime status), so a
    disabled-but-unavailable provider is still honestly labelled unavailable.
    """
    key = source.connector
    config = source.config or {}
    if key == "unavailable":
        return "UNAVAILABLE", str(config.get("reason") or "No authorized integration configured")
    if key in {"nse", "bse", "exchange_disclosure"}:
        if config.get("authorized_endpoint"):
            return "AVAILABLE", "Authorized endpoint configured"
        return "RESTRICTED", "Requires authorized exchange access; the app does not bypass protections"
    if key == "sec_edgar":
        ok, reason = validate_sec_user_agent(settings.sec_user_agent)
        return ("AVAILABLE", "SEC contact configured") if ok else ("NOT_CONFIGURED", reason)
    if key == "rss":
        if not config.get("feed_url"):
            return "NOT_CONFIGURED", "feed_url is not configured"
        return "AVAILABLE", "Public RSS/Atom feed configured"
    if key == "gdelt":
        return ("AVAILABLE", "Keyless public API") if settings.enable_gdelt else ("UNAVAILABLE", "ENABLE_GDELT is false")
    if key == "finnhub":
        return ("AVAILABLE", "API key configured") if settings.finnhub_api_key else ("NOT_CONFIGURED", "FINNHUB_API_KEY is not set")
    if key == "alpha_vantage":
        return ("AVAILABLE", "API key configured") if settings.alpha_vantage_api_key else ("NOT_CONFIGURED", "ALPHA_VANTAGE_API_KEY is not set")
    if key == "fred":
        return ("AVAILABLE", "API key configured") if settings.fred_api_key else ("NOT_CONFIGURED", "FRED_API_KEY is not set")
    if key == "x_api":
        return ("AVAILABLE", "Bearer token configured") if settings.x_bearer_token else ("NOT_CONFIGURED", "X_BEARER_TOKEN is not set")
    if key == "reddit":
        configured = bool(settings.reddit_client_id and settings.reddit_client_secret)
        return ("AVAILABLE", "OAuth credentials configured") if configured else ("NOT_CONFIGURED", "Reddit OAuth credentials are not set")
    return "AVAILABLE", "No required credentials"


def status_for(
    source: Source,
    availability: str,
    runs: list[SourceRun],
    now: datetime,
) -> str:
    if not source.enabled:
        return "disabled"
    if availability in {"NOT_CONFIGURED", "RESTRICTED", "UNAVAILABLE"}:
        return "unconfigured"
    outcome = (source.last_outcome or "").upper()
    if outcome == "RATE_LIMITED":
        return "rate_limited"
    backoff = _aware(source.backoff_until)
    if backoff and backoff > now:
        return "backoff"
    if (source.consecutive_failures or 0) > 0:
        return "failing"
    last_success = _aware(source.last_success_at)
    if last_success is not None and now - last_success > STALE_AFTER:
        return "stale"
    if outcome in {"EMPTY", "NO_NEW_DATA"}:
        last_attempt = _aware(source.last_attempt_at)
        recent_runs = [
            run for run in runs
            if _aware(run.started_at) is not None and now - _aware(run.started_at) <= STALE_AFTER  # type: ignore[operator]
        ]
        received_recently = any(
            (run.records_received or 0) > 0 or (run.duplicates or 0) > 0 for run in recent_runs
        )
        got_200_recently = source.last_http_status == 200 or any(run.http_status == 200 for run in recent_runs)
        if (
            got_200_recently
            and last_attempt is not None
            and now - last_attempt <= STALE_AFTER
            and received_recently
        ):
            return "healthy"
        return "degraded"
    if last_success is None:
        return "degraded"
    return "healthy"


def _latest_freshness(db: Session, source: Source, runs: list[SourceRun]) -> float | None:
    with_freshness = [r.freshness_seconds for r in runs if r.freshness_seconds is not None]
    if with_freshness:
        return float(min(with_freshness))
    latest_event = db.scalar(
        select(func.max(NewsEvent.published_at)).where(NewsEvent.source_id == source.id)
    )
    latest_aware = _aware(latest_event)
    if latest_aware is None:
        return None
    return max(0.0, (datetime.now(timezone.utc) - latest_aware).total_seconds())


def build_connector_health(db: Session, settings: Settings) -> ConnectorHealthSummary:
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=24)
    sources = db.scalars(select(Source).order_by(Source.category, Source.name)).all()
    items: list[SourceHealth] = []
    delay_notes: list[str] = []
    totals = {"docs": 0, "received": 0, "accepted": 0, "rejected": 0, "duplicates": 0, "errors": 0, "rate": 0, "auth": 0}
    last_collection: datetime | None = None
    availability_counts = {"AVAILABLE": 0, "NOT_CONFIGURED": 0, "RESTRICTED": 0, "UNAVAILABLE": 0, "DISABLED": 0}

    for source in sources:
        availability, availability_reason = availability_for(source, settings)
        availability_counts[availability] = availability_counts.get(availability, 0) + 1

        runs = list(
            db.scalars(
                select(SourceRun)
                .where(SourceRun.source_id == source.id, SourceRun.started_at >= since)
                .order_by(SourceRun.started_at.desc())
            ).all()
        )
        all_runs = list(
            db.scalars(
                select(SourceRun)
                .where(SourceRun.source_id == source.id)
                .order_by(SourceRun.started_at.desc())
                .limit(50)
            ).all()
        )
        status = status_for(source, availability, all_runs, now)

        docs = sum(r.documents_ingested for r in runs)
        received = sum(r.records_received or 0 for r in runs)
        accepted = sum(r.records_accepted or 0 for r in runs)
        rejected = sum(r.records_rejected or 0 for r in runs)
        duplicates = sum(r.duplicates for r in runs)
        errors = sum(r.errors for r in runs)
        messages = " ".join((r.error_message or "") for r in runs).lower()
        rate_limited = sum(1 for r in runs if r.rate_limited or (r.outcome or "").upper() == "RATE_LIMITED")
        auth_errors = sum(
            1 for r in runs
            if r.error_message and any(k in r.error_message.lower() for k in ("401", "403", "auth", "token", "key"))
        )
        last_success = _aware(source.last_success_at)
        if last_success and (last_collection is None or last_success > last_collection):
            last_collection = last_success

        raw_docs = db.scalars(
            select(RawDocument)
            .where(RawDocument.source_id == source.id, RawDocument.first_seen_at >= since)
            .limit(500)
        ).all()
        delays = [
            (_aware(d.first_seen_at) - _aware(d.published_at)).total_seconds()  # type: ignore[operator]
            for d in raw_docs
            if d.published_at and d.first_seen_at
        ]
        average_delay = round(sum(delays) / len(delays), 1) if delays else None

        capabilities = source.capabilities or {}
        if capabilities.get("delayed") and not capabilities.get("realtime"):
            delay_notes.append(f"{source.name}: delayed (not real-time)")
        elif capabilities.get("restricted"):
            delay_notes.append(f"{source.name}: restricted/unavailable without authorization")

        latest_run = all_runs[0] if all_runs else None
        items.append(
            SourceHealth(
                source_id=source.id,
                key=source.key,
                name=source.name,
                category=source.category,
                connector=source.connector,
                enabled=source.enabled,
                availability=availability,  # type: ignore[arg-type]
                availability_reason=availability_reason,
                status=status,  # type: ignore[arg-type]
                last_attempt_at=_aware(source.last_attempt_at),
                last_success_at=last_success,
                last_error_at=_aware(source.last_error_at),
                last_error=source.last_error,
                last_http_status=source.last_http_status,
                last_outcome=source.last_outcome,
                consecutive_failures=source.consecutive_failures or 0,
                backoff_until=_aware(source.backoff_until),
                documents_ingested_24h=docs,
                records_received_24h=received,
                records_accepted_24h=accepted,
                records_rejected_24h=rejected,
                duplicates_24h=duplicates,
                errors_24h=errors,
                rate_limited_24h=rate_limited,
                average_delay_seconds=average_delay,
                freshness_seconds=_latest_freshness(db, source, runs),
                capabilities=capabilities,
            )
        )
        totals["docs"] += docs
        totals["received"] += received
        totals["accepted"] += accepted
        totals["rejected"] += rejected
        totals["duplicates"] += duplicates
        totals["errors"] += errors
        totals["rate"] += rate_limited
        totals["auth"] += auth_errors

    return ConnectorHealthSummary(
        active_connectors=sum(1 for i in items if i.status == "healthy"),
        failed_connectors=sum(1 for i in items if i.status == "failing"),
        disabled_connectors=sum(1 for i in items if i.status in {"disabled", "unconfigured"}),
        rate_limited_connectors=sum(1 for i in items if i.status == "rate_limited"),
        backoff_connectors=sum(1 for i in items if i.status == "backoff"),
        sources_available=availability_counts["AVAILABLE"],
        sources_not_configured=availability_counts["NOT_CONFIGURED"],
        sources_restricted=availability_counts["RESTRICTED"],
        sources_unavailable=availability_counts["UNAVAILABLE"],
        last_collection_at=last_collection,
        documents_24h=totals["docs"],
        records_received_24h=totals["received"],
        records_accepted_24h=totals["accepted"],
        records_rejected_24h=totals["rejected"],
        duplicates_24h=totals["duplicates"],
        rate_limit_errors_24h=totals["rate"],
        auth_errors_24h=totals["auth"],
        data_delay_notes=delay_notes[:20],
        sources=items,
        data_mode="live",
    )
