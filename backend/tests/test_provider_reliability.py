"""Provider-health transitions, 429 backoff and polling discipline (offline)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.connectors.base import BaseConnector, NormalizedDocument, ProviderCapabilities
from app.core.config import get_settings
from app.core.errors import (
    ConnectorError,
    ConnectorMalformedResponse,
    ConnectorNotConfigured,
    ConnectorRateLimited,
    ConnectorTimeout,
)
from app.models.sources import Source, SourceRun
from app.services.ingestion import IngestionService
from app.services.provider_health import build_connector_health, status_for


class BehaviorConnector(BaseConnector):
    key = "fake"
    display_name = "Behavior test connector"
    capabilities = ProviderCapabilities(notes="offline test")

    def __init__(self, source, settings, behavior: str):
        super().__init__(source, settings)
        self.behavior = behavior

    async def fetch_updates(self, since=None, limit=50):
        self.last_http_status = 200
        if self.behavior == "success":
            self.records_received = 1
            now = datetime.now(timezone.utc)
            return [
                NormalizedDocument(
                    external_id=uuid.uuid4().hex,
                    url="https://example.com/real-looking",
                    title="Apple beats quarterly earnings expectations",
                    summary="Apple reported stronger revenue.",
                    published_at=now,
                    published_at_original=now.isoformat(),
                )
            ]
        if self.behavior == "empty":
            return []
        if self.behavior == "rate_limit":
            self.last_http_status = 429
            self.rate_limited = True
            raise ConnectorRateLimited("provider said 429")
        if self.behavior == "rate_limit_retry_after":
            self.last_http_status = 429
            self.rate_limited = True
            raise ConnectorRateLimited("provider said 429", retry_after=900)
        if self.behavior == "timeout":
            raise ConnectorTimeout("request timed out")
        if self.behavior == "malformed":
            raise ConnectorMalformedResponse("bad JSON")
        if self.behavior == "not_configured":
            raise ConnectorNotConfigured("missing API key")
        self.last_http_status = 500
        raise ConnectorError("provider exploded")

    def normalize(self, raw):
        raise NotImplementedError


def _factory(behavior: str):
    return lambda source, settings: BehaviorConnector(source, settings, behavior)


def _source(db) -> Source:
    return db.scalar(select(Source).where(Source.key == "gdelt-global"))


async def test_success_updates_last_success(seeded_db):
    db = seeded_db
    source = _source(db)
    run = await IngestionService(db, get_settings(), _factory("success")).run_source(source)
    assert run.outcome == "SUCCESS"
    assert run.status == "success"
    assert run.records_accepted >= 1
    assert source.last_success_at is not None
    assert source.consecutive_failures == 0


async def test_http_200_with_zero_records_is_not_success(seeded_db):
    db = seeded_db
    source = _source(db)
    run = await IngestionService(db, get_settings(), _factory("empty")).run_source(source)
    assert run.http_status == 200
    assert run.outcome == "EMPTY"
    assert run.status == "empty"
    assert source.last_success_at is None
    assert source.last_outcome == "EMPTY"


async def test_rate_limit_sets_backoff_and_blocks_next_poll(seeded_db):
    db = seeded_db
    source = _source(db)
    service = IngestionService(db, get_settings(), _factory("rate_limit"))

    first = await service.run_source(source, force=True)
    assert first.outcome == "RATE_LIMITED"
    assert first.rate_limited is True
    assert first.http_status == 429
    assert source.consecutive_failures == 1
    assert source.backoff_until is not None
    first_delay = first.stats["backoff_seconds"]
    assert first_delay == 60

    blocked = await service.run_source(source, force=False)
    assert blocked.outcome == "BACKOFF"
    assert blocked.documents_found == 0

    second = await service.run_source(source, force=True)
    assert source.consecutive_failures == 2
    assert second.stats["backoff_seconds"] > first_delay


async def test_retry_after_header_is_honoured(seeded_db):
    db = seeded_db
    source = _source(db)
    run = await IngestionService(db, get_settings(), _factory("rate_limit_retry_after")).run_source(source)
    assert run.outcome == "RATE_LIMITED"
    assert run.stats["backoff_seconds"] == 900


async def test_timeout_malformed_and_not_configured_outcomes(seeded_db):
    db = seeded_db
    source = _source(db)

    timeout_run = await IngestionService(db, get_settings(), _factory("timeout")).run_source(source)
    assert timeout_run.outcome == "TIMEOUT"
    assert source.backoff_until is not None

    source.backoff_until = None
    db.commit()
    malformed_run = await IngestionService(db, get_settings(), _factory("malformed")).run_source(source)
    assert malformed_run.outcome == "MALFORMED"

    source.backoff_until = None
    db.commit()
    config_run = await IngestionService(db, get_settings(), _factory("not_configured")).run_source(source)
    assert config_run.outcome == "NOT_CONFIGURED"
    assert config_run.status == "skipped"
    # Missing credentials are persistent - no retry storm/backoff escalation.
    assert source.backoff_until is None
    assert source.last_success_at is None


async def test_failure_outcome_and_polling_interval(seeded_db):
    db = seeded_db
    source = _source(db)
    source.polling_interval_seconds = 3600
    db.commit()

    failure = await IngestionService(db, get_settings(), _factory("failure")).run_source(source)
    assert failure.outcome == "FAILED"
    assert failure.http_status == 500

    source.backoff_until = None
    db.commit()
    success = await IngestionService(db, get_settings(), _factory("success")).run_source(source, force=True)
    assert success.outcome == "SUCCESS"

    not_due = await IngestionService(db, get_settings(), _factory("success")).run_source(source, force=False)
    assert not_due.outcome == "NOT_DUE"


async def test_health_summary_reflects_outcomes(seeded_db):
    db = seeded_db
    source = _source(db)
    await IngestionService(db, get_settings(), _factory("rate_limit")).run_source(source)
    summary = build_connector_health(db, get_settings())
    health = next(item for item in summary.sources if item.source_id == source.id)
    assert health.status == "rate_limited"
    assert health.last_http_status == 429
    assert health.availability == "AVAILABLE"
    assert summary.rate_limited_connectors >= 1


def _bare_source(**overrides) -> Source:
    defaults = dict(key="feed-x", name="Feed X", category="news", connector="rss", enabled=True)
    defaults.update(overrides)
    return Source(**defaults)


def _bare_run(started_at: datetime, *, received: int, duplicates: int = 0, http_status: int = 200) -> SourceRun:
    return SourceRun(
        source_id="src-x",
        started_at=started_at,
        finished_at=started_at,
        status="empty",
        outcome="EMPTY",
        http_status=http_status,
        documents_found=received,
        documents_ingested=0,
        duplicates=duplicates,
        invalid=0,
        errors=0,
        records_received=received,
    )


def test_empty_outcome_with_recent_200_poll_receiving_records_is_healthy():
    now = datetime.now(timezone.utc)
    recent = now - timedelta(hours=1)
    source = _bare_source(
        last_outcome="EMPTY", last_http_status=200, last_attempt_at=recent,
        last_success_at=None, consecutive_failures=0,
    )
    runs = [_bare_run(recent, received=40, duplicates=35)]
    assert status_for(source, "AVAILABLE", runs, now) == "healthy"


def test_no_new_data_with_recent_200_poll_is_healthy():
    now = datetime.now(timezone.utc)
    recent = now - timedelta(minutes=30)
    source = _bare_source(
        last_outcome="NO_NEW_DATA", last_http_status=200, last_attempt_at=recent,
        last_success_at=None, consecutive_failures=0,
    )
    runs = [_bare_run(recent, received=15, duplicates=15)]
    assert status_for(source, "AVAILABLE", runs, now) == "healthy"


def test_empty_outcome_without_received_records_stays_degraded():
    now = datetime.now(timezone.utc)
    recent = now - timedelta(hours=1)
    source = _bare_source(
        last_outcome="EMPTY", last_http_status=200, last_attempt_at=recent,
        last_success_at=None, consecutive_failures=0,
    )
    assert status_for(source, "AVAILABLE", [_bare_run(recent, received=0)], now) == "degraded"
    # Non-200 recent polls stay degraded even if records arrived.
    failing = _bare_source(
        last_outcome="EMPTY", last_http_status=500, last_attempt_at=recent,
        last_success_at=None, consecutive_failures=0,
    )
    assert status_for(failing, "AVAILABLE", [_bare_run(recent, received=10, http_status=500)], now) == "degraded"
    # Old polls (outside the stale window) stay degraded.
    old = now - timedelta(hours=48)
    stale_source = _bare_source(
        last_outcome="EMPTY", last_http_status=200, last_attempt_at=old,
        last_success_at=None, consecutive_failures=0,
    )
    assert status_for(stale_source, "AVAILABLE", [_bare_run(old, received=10)], now) == "degraded"
