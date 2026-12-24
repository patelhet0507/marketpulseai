"""Colab job exchange lifecycle: claim -> heartbeat -> result -> replay."""

from __future__ import annotations

from sqlalchemy import select

from app.models.ai import ModelRegistry, Prediction
from app.models.events import EventEntity, NewsEvent
from app.models.market import Exchange, Instrument


def _worker_output(ticker: str, exchange: str, company: str) -> dict:
    return {
        "event_category": "earnings_surprise",
        "ticker": ticker,
        "exchange": exchange,
        "company_name": company,
        "sentiment": "positive",
        "direction": "bullish",
        "impact_category": "high",
        "probabilities": {"bullish": 0.55, "bearish": 0.25, "neutral": 0.20},
        "expected_abnormal_return": 0.012,
        "horizon_days": 3,
        "model_confidence": 0.62,
        "evidence_quality": 0.8,
        "event_novelty": 0.7,
        "explanation": "Worker model output for the job-exchange lifecycle test.",
        "source_urls": [],
        "risk_factors": ["test risk"],
        "missing_information": ["test missing"],
        "model_name": "colab-test-model",
        "model_version": "0.1",
        "is_calibrated": True,  # must be ignored unless server-verified
    }


def test_job_lifecycle_and_idempotent_results(demo_db, client, experiment_headers):
    db = demo_db
    row = db.execute(
        select(NewsEvent, Instrument, Exchange)
        .join(EventEntity, EventEntity.event_id == NewsEvent.id)
        .join(Instrument, Instrument.id == EventEntity.instrument_id)
        .join(Exchange, Exchange.id == Instrument.exchange_id)
        .where(Instrument.ticker == "RELIANCE")
        .limit(1)
    ).first()
    event, instrument, exchange = row

    # Unauthorized worker calls are rejected.
    assert client.get("/api/ml/jobs/next?worker_id=intruder").status_code == 401

    created = client.post(
        "/api/ml/jobs",
        json={"kind": "inference", "payload": {"event_ids": [event.id]}, "idempotency_key": "test-job-1"},
    )
    assert created.status_code == 200, created.text
    job_id = created.json()["id"]

    # Idempotent creation.
    again = client.post(
        "/api/ml/jobs",
        json={"kind": "inference", "payload": {"event_ids": [event.id]}, "idempotency_key": "test-job-1"},
    )
    assert again.json()["id"] == job_id

    claimed = client.get(
        "/api/ml/jobs/next?worker_id=colab-worker-1", headers=experiment_headers
    )
    assert claimed.status_code == 200
    job = claimed.json()
    assert job["id"] == job_id
    assert job["status"] == "CLAIMED"

    heartbeat = client.post(
        "/api/ml/heartbeat",
        json={
            "worker_id": "colab-worker-1",
            "current_job_id": job_id,
            "current_model": "colab-test-model",
            "extend_lease_seconds": 600,
        },
        headers=experiment_headers,
    )
    assert heartbeat.status_code == 200
    assert heartbeat.json()["worker_id"] == "colab-worker-1"

    submission = {
        "worker_id": "colab-worker-1",
        "model_name": "colab-test-model",
        "model_version": "0.1",
        "metrics": {"eval_loss": 0.42},
        "predictions": [
            {
                "event_id": event.id,
                "instrument_id": instrument.id,
                "output": _worker_output(instrument.ticker, exchange.code, instrument.name),
            }
        ],
        "logs": "ok",
    }
    result = client.post(
        f"/api/ml/jobs/{job_id}/result", json=submission, headers=experiment_headers
    )
    assert result.status_code == 200, result.text
    ack = result.json()
    assert ack["accepted_predictions"] == 1
    assert ack["rejected_predictions"] == 0

    db.expire_all()
    model = db.scalar(select(ModelRegistry).where(ModelRegistry.name == "colab-test-model"))
    assert model is not None
    prediction = db.scalar(select(Prediction).where(Prediction.model_id == model.id))
    assert prediction is not None
    # A worker cannot self-certify calibration.
    assert prediction.is_calibrated is False
    assert prediction.features["submitted_calibrated_flag_ignored"] is True

    replay = client.post(
        f"/api/ml/jobs/{job_id}/result", json=submission, headers=experiment_headers
    )
    assert replay.status_code == 200
    assert replay.json()["idempotent_replay"] is True

    changed = {**submission, "logs": "different"}
    changed["predictions"] = [
        {
            **submission["predictions"][0],
            "output": {**submission["predictions"][0]["output"], "explanation": "A different explanation entirely."},
        }
    ]
    conflict = client.post(
        f"/api/ml/jobs/{job_id}/result", json=changed, headers=experiment_headers
    )
    assert conflict.status_code == 409


def test_model_and_experiment_serialization(seeded_db, client, experiment_headers):
    models = client.get("/api/ml/models")
    assert models.status_code == 200, models.text
    assert any(row["name"] == "baseline-heuristic" for row in models.json())

    created = client.post(
        "/api/ml/experiments",
        json={"name": "serialization-regression", "notebook": "00_environment_and_connectivity.ipynb"},
        headers=experiment_headers,
    )
    assert created.status_code == 200, created.text
    experiment_id = created.json()["id"]

    fetched = client.get(f"/api/ml/experiments/{experiment_id}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["name"] == "serialization-regression"

    # MLflow export is available only when mlflow is installed; the response
    # must state the truth either way.
    export = client.post(f"/api/ml/experiments/{experiment_id}/export-mlflow")
    assert export.status_code == 200, export.text
    assert "exported" in export.json()


def test_worker_with_invalid_token_rejected(client):
    response = client.get(
        "/api/ml/jobs/next?worker_id=w1", headers={"Authorization": "Bearer not-a-real-token"}
    )
    assert response.status_code == 401


def test_colab_status_and_metrics_endpoints(demo_db, client):
    status = client.get("/api/ml/status")
    assert status.status_code == 200
    payload = status.json()
    assert payload["connected"] is False
    assert "pending_jobs" in payload

    metrics = client.get("/api/ml/metrics")
    assert metrics.status_code == 200
    body = metrics.json()
    assert body["evaluated_predictions"] == 0  # synthetic outcomes are excluded
    assert body["synthetic_evaluations"] >= 1
    assert "profitability" in body["disclaimer"]
