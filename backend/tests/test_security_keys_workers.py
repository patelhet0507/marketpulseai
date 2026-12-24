"""API-key hardening and Colab worker authorization tests."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.security import hash_token
from app.db.base import new_uuid, utcnow
from app.db.session import SessionLocal
from app.main import app
from app.models.ai import MLJob
from app.models.user import ApiToken, AuditLog, User
from app.services.auth import ensure_bootstrap_owner

TEST_SECRET = "keys-workers-test-secret-0123456789abcdef"
PASSWORD = "Str0ng-Passphrase!2026"


@pytest.fixture()
def key_client(db):
    settings = get_settings().model_copy(update={
        "registration_enabled": True,
        "auth_secret_key": TEST_SECRET,
        "api_key": "",
        "rate_limit_enabled": False,
    })
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as client:
        yield client, settings
    app.dependency_overrides.clear()


def _register_and_headers(client, settings, email="keys@example.com"):
    resp = client.post("/api/auth/register", json={"email": email, "display_name": "Keys", "password": PASSWORD})
    assert resp.status_code == 201, resp.text
    from test_security_rbac import owner_headers

    promote = client.patch(
        f"/api/auth/users/{resp.json()['user']['id']}",
        json={"role": "RESEARCHER"},
        headers=owner_headers(settings),
    )
    assert promote.status_code == 200, promote.text
    login = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_personal_api_key_lifecycle_and_audit(key_client):
    client, settings = key_client
    headers = _register_and_headers(client, settings)
    created = client.post("/api/auth/api-keys", json={
        "name": "script-key", "scopes": ["read"], "expires_in_days": 7
    }, headers=headers)
    assert created.status_code == 201, created.text
    body = created.json()
    token = body["token"]
    assert token.startswith("mpk_")
    assert body["prefix"] == token[:12]
    assert client.get("/api/overview", headers={"X-API-Key": token}).status_code == 200
    assert client.post("/api/watchlists", json={"name": "Key write"}, headers={"X-API-Key": token}).status_code == 403

    with SessionLocal() as session:
        row = session.scalar(select(ApiToken).where(ApiToken.id == body["id"]))
        assert row.token_hash == hash_token(token, settings)
        assert token not in row.token_hash
        assert row.last_used_at is not None
        assert row.kind == "personal"
        audits = session.scalars(select(AuditLog).where(AuditLog.action == "auth.api_key.create")).all()
        assert audits and token not in str(audits[0].detail)

    rotated = client.post(f"/api/auth/api-keys/{body['id']}/rotate", headers=headers)
    assert rotated.status_code == 200, rotated.text
    new_token = rotated.json()["token"]
    assert new_token != token
    assert client.get("/api/overview", headers={"X-API-Key": token}).status_code == 401
    assert client.get("/api/overview", headers={"X-API-Key": new_token}).status_code == 200

    revoked = client.delete(f"/api/auth/api-keys/{rotated.json()['id']}", headers=headers)
    assert revoked.status_code == 200
    assert client.get("/api/overview", headers={"X-API-Key": new_token}).status_code == 401
    with SessionLocal() as session:
        assert session.scalar(select(AuditLog).where(AuditLog.action == "auth.api_key.revoke")) is not None

    # Explicit expiry.
    expired = client.post("/api/auth/api-keys", json={
        "name": "expired-key", "scopes": ["read"], "expires_in_days": 1
    }, headers=headers).json()
    with SessionLocal() as session:
        row = session.get(ApiToken, expired["id"])
        row.expires_at = utcnow() - timedelta(minutes=1)
        session.commit()
    assert client.get("/api/overview", headers={"X-API-Key": expired["token"]}).status_code == 401


def _create_worker_token(settings, *, name="worker-alpha", scopes=None, expires_at=None) -> str:
    plaintext = f"mpw_{new_uuid().replace('-', '')}{new_uuid().replace('-', '')}"
    with SessionLocal() as session:
        owner = ensure_bootstrap_owner(session)
        session.add(ApiToken(
            id=new_uuid(), name=name, token_hash=hash_token(plaintext, settings),
            kind="worker", user_id=owner.id, scopes=scopes or ["ml:read", "ml:write"],
            expires_at=expires_at,
        ))
        session.commit()
    return plaintext


def test_worker_token_scopes_identity_leases_and_idempotency(key_client):
    from test_security_rbac import owner_headers

    client, settings = key_client
    dashboard_headers = owner_headers(settings)
    read_only = _create_worker_token(settings, scopes=["ml:read"])
    read_write = _create_worker_token(settings, name="worker-alpha")

    job = client.post("/api/ml/jobs", json={"kind": "inference", "payload": {"connectivity_test": True}},
                      headers=dashboard_headers)
    assert job.status_code == 200, job.text
    job_id = job.json()["id"]

    # Read-only token cannot submit results.
    claimed = client.get(f"/api/ml/jobs/next?worker_id=worker-alpha&lease_seconds=900",
                         headers={"Authorization": f"Bearer {read_only}"})
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["id"] == job_id
    submission = {"worker_id": "worker-alpha", "model_name": "probe", "model_version": "0.1", "predictions": []}
    assert client.post(f"/api/ml/jobs/{job_id}/result", json=submission,
                       headers={"Authorization": f"Bearer {read_only}"}).status_code == 403

    # A token bound to worker-alpha cannot submit as worker-beta.
    impersonation = {**submission, "worker_id": "worker-beta"}
    assert client.post(f"/api/ml/jobs/{job_id}/result", json=impersonation,
                       headers={"Authorization": f"Bearer {read_write}"}).status_code == 403

    # Expired lease rejection and idempotent replay with a valid lease.
    with SessionLocal() as session:
        row = session.get(MLJob, job_id)
        row.lease_expires_at = utcnow() - timedelta(seconds=10)
        session.commit()
    expired_lease = client.post(f"/api/ml/jobs/{job_id}/result", json=submission,
                                headers={"Authorization": f"Bearer {read_write}"})
    assert expired_lease.status_code == 409
    assert "lease" in expired_lease.json()["detail"].lower()

    reclaimed = client.get("/api/ml/jobs/next?worker_id=worker-alpha&lease_seconds=900",
                           headers={"Authorization": f"Bearer {read_write}"})
    assert reclaimed.status_code == 200 and reclaimed.json()["id"] == job_id
    first = client.post(f"/api/ml/jobs/{job_id}/result", json=submission,
                        headers={"Authorization": f"Bearer {read_write}"})
    assert first.status_code == 200, first.text
    replay = client.post(f"/api/ml/jobs/{job_id}/result", json=submission,
                         headers={"Authorization": f"Bearer {read_write}"})
    assert replay.status_code == 200 and replay.json()["idempotent_replay"] is True

    # Other workers cannot extend or claim a job owned by worker-alpha.
    other = _create_worker_token(settings, name="worker-beta")
    bad_heartbeat = client.post("/api/ml/heartbeat", json={
        "worker_id": "worker-beta", "current_job_id": job_id, "extend_lease_seconds": 900
    }, headers={"Authorization": f"Bearer {other}"})
    assert bad_heartbeat.status_code == 200  # heartbeat accepted, but lease not extended
    with SessionLocal() as session:
        row = session.get(MLJob, job_id)
        assert row.claimed_by == "worker-alpha"
        assert row.status == "SUCCEEDED"

    # Invalid / expired / revoked worker credentials are rejected.
    assert client.post("/api/ml/heartbeat", json={"worker_id": "worker-beta"},
                       headers={"Authorization": "Bearer not-a-valid-token"}).status_code == 401
    expired_token = _create_worker_token(settings, name="worker-expired",
                                         expires_at=utcnow() - timedelta(minutes=1))
    assert client.post("/api/ml/heartbeat", json={"worker_id": "worker-expired"},
                       headers={"Authorization": f"Bearer {expired_token}"}).status_code == 401
    with SessionLocal() as session:
        row = session.scalar(select(ApiToken).where(ApiToken.name == "worker-beta"))
        row.revoked = True
        row.revoked_at = utcnow()
        session.commit()
    assert client.post("/api/ml/heartbeat", json={"worker_id": "worker-beta"},
                       headers={"Authorization": f"Bearer {other}"}).status_code == 401

    with SessionLocal() as session:
        audits = session.scalars(select(AuditLog).where(AuditLog.action == "ml.job.result")).all()
        assert audits
        assert all(read_only not in str(a.detail) and read_write not in str(a.detail) for a in audits)
