from __future__ import annotations


def test_health_endpoint(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] in {"ok", "degraded"}
    assert payload["database"] == "ok"
    assert payload["demo_mode"] is False


def test_head_requests_supported_for_uptime_monitors(client):
    # UptimeRobot-style probes use HEAD; health and root routes must not 405.
    assert client.head("/api/health").status_code == 200
    assert client.head("/api/health/live").status_code == 200
    # Readiness is 503 in the test DB (no alembic_version table) — the point
    # is that HEAD is routed (not 405); production returns 200 there.
    assert client.head("/api/health/ready").status_code in (200, 503)
    assert client.head("/").status_code == 200
    assert client.head("/api").status_code == 200


def test_api_base_url_serves_root_payload(client):
    response = client.get("/api")
    assert response.status_code == 200
    payload = response.json()
    assert payload["no_automated_trading"] is True
    assert payload["api"] == "/api"
    assert client.get("/api/").status_code == 200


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
