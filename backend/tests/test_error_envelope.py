"""Standardized error envelope contract (notification/error-system spec §9)."""

from __future__ import annotations


def test_404_uses_standard_envelope(client):
    resp = client.get("/api/this-route-does-not-exist-xyz")
    assert resp.status_code == 404
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "NOT_FOUND"
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert "request_id" in body["error"]
    # Backwards-compatible detail remains a string.
    assert isinstance(body["detail"], str)


def test_422_validation_envelope_keeps_detail_array_and_safe_fields(client):
    resp = client.post("/api/auth/login", json={})
    assert resp.status_code == 422
    body = resp.json()
    assert body["success"] is False
    assert body["error"]["code"] == "VALIDATION_ERROR"
    # Legacy clients still receive the FastAPI detail array.
    assert isinstance(body["detail"], list) and body["detail"]
    # Standardized details expose secret-free field errors.
    fields = body["error"]["details"]["fields"]
    assert fields and all("message" in f and "field" in f for f in fields)
    # Submitted secrets must never be echoed back in the safe field list.
    assert "password" not in str(fields).lower() or all("input" not in f for f in fields)


def test_405_uses_status_code(client):
    resp = client.delete("/api/health/live")
    assert resp.status_code in {405, 404}
    if resp.status_code == 405:
        assert resp.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
