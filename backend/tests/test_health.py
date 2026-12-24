from __future__ import annotations


def test_health_endpoint(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] in {"ok", "degraded"}
    assert payload["database"] == "ok"
    assert payload["demo_mode"] is False


def test_root_declares_no_trading(client):
    response = client.get("/")
    assert response.status_code == 200
    payload = response.json()
    assert payload["no_automated_trading"] is True
    assert payload["api"] == "/api"


def test_ingestion_requires_known_source(client, seeded_db):
    source_id = seeded_db.execute(
        __import__("sqlalchemy").text("SELECT id FROM sources LIMIT 1")
    ).scalar()
    response = client.post(f"/api/sources/{source_id}/run")
    assert response.status_code in (200, 503, 502)
