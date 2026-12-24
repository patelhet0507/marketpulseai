"""Ingestion orchestration with honest provider-outcome bookkeeping.

Key rule: a successful HTTP request is not a successful ingestion.
- HTTP 200 with zero valid records -> outcome EMPTY (never counted as success).
- HTTP 429 -> outcome RATE_LIMITED + exponential backoff.
- timeouts / malformed payloads / provider errors -> distinct outcomes.
- missing configuration -> NOT_CONFIGURED (no retry storm).
- no source is polled more often than its polling interval or while backing off.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.base import BaseConnector
from app.connectors.registry import build_connector
from app.core.config import Settings
from app.core.errors import (
    ConnectorError,
    ConnectorMalformedResponse,
    ConnectorNotConfigured,
    ConnectorRateLimited,
    ConnectorTimeout,
    ConnectorUnavailable,
)
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.sources import IngestionJob, Source, SourceRun
from app.services.event_processing import EventProcessor
from app.services.notifications import NotificationService
from app.services.predictions import PredictionService

logger = get_logger(__name__)

BACKOFF_BASE_SECONDS = 60
BACKOFF_MAX_SECONDS = 3600


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class IngestionService:
    def __init__(
        self,
        db: Session,
        settings: Settings,
        connector_factory: Callable[[Source, Settings], BaseConnector] = build_connector,
    ):
        self.db = db
        self.settings = settings
        self.connector_factory = connector_factory

    # -- bookkeeping helpers -------------------------------------------------

    @staticmethod
    def _backoff_delay(failures: int, retry_after: int | None = None) -> int:
        if retry_after:
            return min(max(retry_after, BACKOFF_BASE_SECONDS), BACKOFF_MAX_SECONDS)
        return min(BACKOFF_MAX_SECONDS, BACKOFF_BASE_SECONDS * (2 ** max(0, failures - 1)))

    def _finalize(
        self,
        run: SourceRun,
        source: Source,
        started: datetime,
        *,
        status: str,
        outcome: str,
        error: str | None = None,
        http_status: int | None = None,
        rate_limited: bool = False,
    ) -> SourceRun:
        finished = utcnow()
        run.finished_at = finished
        run.status = status
        run.outcome = outcome
        run.rate_limited = rate_limited
        if http_status is not None:
            run.http_status = http_status
            source.last_http_status = http_status
        if error:
            run.error_message = error[:2000]
        run.duration_ms = int((finished - started).total_seconds() * 1000)
        source.last_outcome = outcome
        return run

    def _record_failure(
        self,
        run: SourceRun,
        source: Source,
        started: datetime,
        *,
        status: str,
        outcome: str,
        message: str,
        http_status: int | None,
        rate_limited: bool = False,
        backoff: bool = True,
        retry_after: int | None = None,
        commit: bool = True,
    ) -> SourceRun:
        source.consecutive_failures = (source.consecutive_failures or 0) + 1
        if backoff:
            delay = self._backoff_delay(source.consecutive_failures, retry_after)
            source.backoff_until = utcnow() + timedelta(seconds=delay)
            run.stats = {**(run.stats or {}), "backoff_seconds": delay}
        source.last_error = message[:2000]
        source.last_error_at = utcnow()
        self._finalize(
            run, source, started,
            status=status, outcome=outcome, error=message,
            http_status=http_status, rate_limited=rate_limited,
        )
        if outcome.upper() in {"FAILED", "RATE_LIMITED", "TIMEOUT"}:
            NotificationService(self.db, self.settings).on_provider_warning(
                source, outcome, message
            )
        if commit:
            self.db.commit()
        return run

    @staticmethod
    def _freshness_seconds(documents: list) -> float | None:
        stamps = [doc.published_at for doc in documents if getattr(doc, "published_at", None)]
        if not stamps:
            return None
        newest = max(stamps)
        if newest.tzinfo is None:
            newest = newest.replace(tzinfo=timezone.utc)
        return max(0.0, (utcnow() - newest.astimezone(timezone.utc)).total_seconds())

    # -- single source -------------------------------------------------------

    async def run_source(
        self,
        source: Source,
        *,
        since: datetime | None = None,
        limit: int = 50,
        auto_predict: bool = True,
        prediction_horizon: int = 3,
        commit: bool = True,
        force: bool = True,
    ) -> SourceRun:
        started = utcnow()
        run = SourceRun(source_id=source.id, started_at=started, status="running", stats={})
        self.db.add(run)
        self.db.flush()

        if not source.enabled:
            return self._finalize_and_commit(
                run, source, started, status="skipped", outcome="DISABLED",
                error="Source is disabled", commit=commit,
            )

        backoff_until = _aware(source.backoff_until)
        if not force and backoff_until and backoff_until > started:
            return self._finalize_and_commit(
                run, source, started, status="skipped", outcome="BACKOFF",
                error=f"Backing off until {backoff_until.isoformat()} after repeated failures",
                commit=commit,
            )

        last_attempt = _aware(source.last_attempt_at)
        if (
            not force
            and last_attempt
            and (started - last_attempt).total_seconds() < source.polling_interval_seconds
        ):
            return self._finalize_and_commit(
                run, source, started, status="skipped", outcome="NOT_DUE",
                error=f"Polling interval {source.polling_interval_seconds}s has not elapsed",
                commit=commit,
            )

        source.last_attempt_at = started
        connector = self.connector_factory(source, self.settings)

        try:
            documents = await connector.fetch_updates(since=since, limit=limit)
        except ConnectorNotConfigured as exc:
            return self._record_failure(
                run, source, started, status="skipped", outcome="NOT_CONFIGURED",
                message=str(exc), http_status=connector.last_http_status, backoff=False, commit=commit,
            )
        except ConnectorRateLimited as exc:
            return self._record_failure(
                run, source, started, status="failed", outcome="RATE_LIMITED",
                message=str(exc), http_status=connector.last_http_status or 429,
                rate_limited=True, retry_after=exc.retry_after, commit=commit,
            )
        except ConnectorTimeout as exc:
            return self._record_failure(
                run, source, started, status="failed", outcome="TIMEOUT",
                message=str(exc), http_status=connector.last_http_status, commit=commit,
            )
        except ConnectorMalformedResponse as exc:
            return self._record_failure(
                run, source, started, status="failed", outcome="MALFORMED",
                message=str(exc), http_status=connector.last_http_status, commit=commit,
            )
        except ConnectorUnavailable as exc:
            return self._record_failure(
                run, source, started, status="skipped", outcome="UNAVAILABLE",
                message=str(exc), http_status=connector.last_http_status, backoff=False, commit=commit,
            )
        except ConnectorError as exc:
            return self._record_failure(
                run, source, started, status="failed", outcome="FAILED",
                message=str(exc), http_status=connector.last_http_status, commit=commit,
            )
        except Exception as exc:  # defensive: never lose the run record
            logger.exception("Unexpected connector failure for %s", source.key)
            return self._record_failure(
                run, source, started, status="failed", outcome="FAILED",
                message=f"{type(exc).__name__}: {exc}", http_status=connector.last_http_status, commit=commit,
            )

        # The request itself succeeded from here on.
        source.last_http_status = connector.last_http_status
        source.consecutive_failures = 0
        source.backoff_until = None
        run.http_status = connector.last_http_status
        run.documents_found = len(documents)
        run.records_received = connector.records_received or len(documents)
        run.freshness_seconds = self._freshness_seconds(documents)
        run.records_rejected = connector.records_rejected

        if not documents:
            # HTTP 200 with zero usable records is NOT a success.
            return self._finalize_and_commit(
                run, source, started, status="empty", outcome="EMPTY",
                error=(
                    "Provider responded but returned no usable records"
                    + (f" (HTTP {connector.last_http_status})" if connector.last_http_status else "")
                ),
                commit=commit,
            )

        processor = EventProcessor(self.db, self.settings)
        predictor = PredictionService(self.db, self.settings)
        created_event_ids: list[str] = []
        prediction_count = 0

        for document in documents:
            try:
                with self.db.begin_nested():
                    result = processor.process(source, document)
                    if result.status == "created" and result.event is not None:
                        created_event_ids.append(result.event.id)
                        if auto_predict:
                            prediction_result = predictor.predict_event(
                                result.event, horizon_days=prediction_horizon
                            )
                            prediction_count += len(prediction_result.created)
                        if not auto_predict or not prediction_result.created:
                            NotificationService(self.db, self.settings).on_event_created(result.event, [])
                    elif result.status == "duplicate":
                        run.duplicates += 1
                    else:
                        run.invalid += 1
                if result.status == "created":
                    run.documents_ingested += 1
            except Exception as exc:
                logger.warning("Document processing failed for %s: %s", source.key, exc)
                run.errors += 1

        run.records_accepted = run.documents_ingested
        run.records_rejected = (run.records_rejected or 0) + run.invalid + run.errors
        run.stats = {
            **(run.stats or {}),
            "created_event_ids": created_event_ids,
            "predictions_created": prediction_count,
            "connector": connector.key,
            "capabilities": connector.capabilities.as_dict(),
            "provider_note": connector.provider_note or None,
        }

        if run.documents_ingested > 0:
            outcome = "SUCCESS"
            status = "success" if run.errors == 0 else "partial"
            source.last_success_at = utcnow()
        elif run.duplicates > 0:
            outcome = "NO_NEW_DATA"
            status = "success"
        else:
            outcome = "EMPTY"
            status = "empty"

        return self._finalize_and_commit(
            run, source, started, status=status, outcome=outcome, commit=commit,
        )

    def _finalize_and_commit(
        self,
        run: SourceRun,
        source: Source,
        started: datetime,
        *,
        status: str,
        outcome: str,
        error: str | None = None,
        commit: bool = True,
    ) -> SourceRun:
        self._finalize(run, source, started, status=status, outcome=outcome, error=error)
        if commit:
            self.db.commit()
        return run

    # -- all sources ---------------------------------------------------------

    async def run_all(
        self,
        *,
        source_keys: list[str] | None = None,
        since_hours: int = 24,
        max_documents_per_source: int = 50,
        auto_predict: bool = True,
        prediction_horizon: int = 3,
        force: bool = True,
    ) -> IngestionJob:
        job = IngestionJob(
            job_type="collect",
            status="running",
            scheduled_at=utcnow(),
            started_at=utcnow(),
        )
        self.db.add(job)
        self.db.flush()

        query = select(Source).where(Source.enabled.is_(True)).order_by(Source.category, Source.key)
        if source_keys:
            query = query.where(Source.key.in_(source_keys))
        sources = self.db.scalars(query).all()

        since = datetime.now(timezone.utc) - timedelta(hours=since_hours)
        summaries: list[dict] = []
        for source in sources:
            run = await self.run_source(
                source,
                since=since,
                limit=max_documents_per_source,
                auto_predict=auto_predict,
                prediction_horizon=prediction_horizon,
                commit=False,
                force=force,
            )
            summaries.append(
                {
                    "source": source.key,
                    "run_id": run.id,
                    "status": run.status,
                    "outcome": run.outcome,
                    "found": run.documents_found,
                    "ingested": run.documents_ingested,
                    "duplicates": run.duplicates,
                    "errors": run.errors,
                    "error": run.error_message,
                }
            )

        job.finished_at = utcnow()
        job.status = "success"
        job.stats = {"sources": summaries, "source_count": len(sources)}
        self.db.commit()
        return job
