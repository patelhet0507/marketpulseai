"""Dashboard data-quality aggregation from actual database values."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from app.models.sources import Source, SourceRun


def test_overview_data_foundation(demo_db, client):
    response = client.get("/api/overview")
    assert response.status_code == 200, response.text
    quality = response.json()["data_quality"]

    assert quality["demo_events"] == 5
    assert quality["real_events"] == 0
    assert quality["instruments_with_prices"] >= 5
    assert quality["instruments_total"] >= 32
    labels = {row["label"] for row in quality["statuses"]}
    assert {"REAL DATA", "DEMO DATA", "UNVERIFIED", "STALE", "NOT_CONFIGURED", "UNAVAILABLE"} <= labels
    assert set(quality["provider_health"]) >= {"healthy", "failing", "rate_limited", "backoff"}
    assert quality["delayed_sources"] >= 1


def test_overview_counts_real_events_separately(demo_db, make_event, client):
    make_event(headline="Apple announces a real product event")
    quality = client.get("/api/overview").json()["data_quality"]
    assert quality["real_events"] == 1
    assert quality["demo_events"] == 5


def test_overview_failed_ingestion_and_latest_success(demo_db, client):
    db = demo_db
    source = db.scalar(select(Source).where(Source.key == "gdelt-global"))
    now = datetime.now(timezone.utc)
    db.add(SourceRun(source_id=source.id, started_at=now, status="failed", outcome="RATE_LIMITED", http_status=429, rate_limited=True))
    db.add(SourceRun(source_id=source.id, started_at=now, finished_at=now, status="success", outcome="SUCCESS"))
    db.commit()

    quality = client.get("/api/overview").json()["data_quality"]
    assert quality["failed_ingestions_24h"] >= 1
    assert quality["latest_successful_ingestion"] is not None


def test_source_health_availability_and_quality_api(demo_db, client):
    health = client.get("/api/sources/health")
    assert health.status_code == 200
    body = health.json()
    assert body["sources_available"] >= 1
    assert body["sources_restricted"] >= 1   # NSE/BSE
    assert body["sources_unavailable"] >= 1  # Reuters/Bloomberg/FT
    assert body["sources_not_configured"] >= 1  # FRED/Finnhub without keys
    assert body["rate_limit_errors_24h"] >= 0

    catalog = client.get("/api/sources/catalog").json()
    assert catalog["configuration"]["sec_edgar"]["required_env"] == "SEC_USER_AGENT"

    quality = client.get("/api/data-quality/summary")
    assert quality.status_code == 200
    assert quality.json()["synthetic_bars"] >= 600
    assert quality.json()["instruments_stale"] >= 0


def test_ml_metrics_exclude_synthetic(demo_db, client):
    metrics = client.get("/api/ml/metrics").json()
    assert metrics["evaluated_predictions"] == 0
    assert metrics["synthetic_evaluations"] >= 1
