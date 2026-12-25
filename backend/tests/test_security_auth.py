"""Offline authentication, token lifecycle and password security tests."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.password import hash_password, validate_password_strength, verify_password
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.main import app
from app.models.user import AuditLog, RefreshToken, User
from app.services.auth import ensure_bootstrap_owner

TEST_SECRET = "unit-test-only-secret-not-for-production-0123456789"


@pytest.fixture()
def auth_client(db):
    settings = get_settings().model_copy(update={
        "registration_enabled": True,
        "password_reset_enabled": True,
        "auth_secret_key": TEST_SECRET,
        "auth_cookie_samesite": "lax",
        "cookie_auth_enabled": True,
        "api_key": "",
        "rate_limit_enabled": False,
    })
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as c:
        yield c, settings
    app.dependency_overrides.clear()


def _register(client, email="researcher@example.com", password="Str0ng-Passphrase!2026"):
    resp = client.post("/api/auth/register", json={"email": email, "display_name": "Res", "password": password})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _login(client, email="researcher@example.com", password="Str0ng-Passphrase!2026"):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_password_hashing_uses_salted_bcrypt_and_policy(db):
    settings = get_settings()
    first = hash_password("Str0ng-Passphrase!2026", settings)
    second = hash_password("Str0ng-Passphrase!2026", settings)
    assert first.startswith("bcrypt_sha256$")
    assert first != second  # distinct salts
    assert verify_password("Str0ng-Passphrase!2026", first)
    assert not verify_password("Wrong-Passphrase!2026", first)
    assert not verify_password("Str0ng-Passphrase!2026", "!bootstrap-owner-password-disabled")
    assert not verify_password("Str0ng-Passphrase!2026", "not-a-hash")
    # Long passphrase (>72 bytes) must not be truncated by bcrypt.
    long_pw = "Abcdef123!," * 9
    assert verify_password(long_pw, hash_password(long_pw, settings))
    assert not verify_password(long_pw + "x", hash_password(long_pw, settings))
    with pytest.raises(ValueError):
        validate_password_strength("short1A", settings)
    with pytest.raises(ValueError):
        validate_password_strength("Password12345", settings)


def test_register_login_me_and_secure_cookies(auth_client):
    client, settings = auth_client
    assert client.get("/api/auth/config").json()["registration_enabled"] is True
    body = _register(client)
    assert body["user"]["email"] == "researcher@example.com"
    assert body["user"]["role"] == "VIEWER"
    assert "password_hash" not in body["user"]
    assert "Str0ng-Passphrase!2026" not in str(body)
    assert body["permissions"]
    set_cookie = _login(client).headers.get_list("set-cookie")
    assert any("mp_refresh=" in c and "HttpOnly" in c and "SameSite=lax" in c and "Path=/api/auth" in c for c in set_cookie)
    assert any("mp_csrf=" in c and "HttpOnly" not in c for c in set_cookie)

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200, me.text
    assert me.json()["user"]["email"] == "researcher@example.com"
    assert "users:manage" not in me.json()["permissions"]

    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.email == "researcher@example.com"))
        assert user.password_hash.startswith("bcrypt_sha256$")
        assert "Str0ng-Passphrase!2026" not in user.password_hash


def test_invalid_credentials_and_login_failure_audit(auth_client):
    client, _ = auth_client
    _register(client)
    bad = _login(client, password="Wrong-Passphrase!2026")
    assert bad.status_code == 401
    assert bad.json()["detail"] == "Invalid credentials"
    nonexistent = _login(client, email="nobody@example.com")
    assert nonexistent.json()["detail"] == "Invalid credentials"
    with SessionLocal() as session:
        failures = session.scalars(
            select(AuditLog).where(AuditLog.action == "auth.login", AuditLog.outcome == "FAILURE")
        ).all()
        assert len(failures) >= 2
        assert all("Wrong-Passphrase!2026" not in str(row.detail) for row in failures)
        assert failures[0].correlation_id


def test_refresh_rotation_and_reuse_detection(auth_client):
    client, _ = auth_client
    body = _register(client)
    first_refresh = next(
        c.split("=", 1)[1].split(";", 1)[0]
        for c in _login(client).headers.get_list("set-cookie")
        if c.startswith("mp_refresh=")
    )
    rotated = client.post("/api/auth/refresh")
    assert rotated.status_code == 200, rotated.text
    second_refresh = next(
        c.split("=", 1)[1].split(";", 1)[0]
        for c in rotated.headers.get_list("set-cookie")
        if c.startswith("mp_refresh=")
    )
    assert second_refresh != first_refresh
    # Replaying the already-rotated token must revoke the entire family.
    client.cookies.clear()
    replay = client.post("/api/auth/refresh", json={"refresh_token": first_refresh})
    assert replay.status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    with SessionLocal() as session:
        reuse = session.scalar(select(AuditLog).where(AuditLog.action == "auth.refresh_reuse_detected"))
        assert reuse is not None
        family = reuse.detail["family_id"]
        rows = session.scalars(select(RefreshToken).where(RefreshToken.family_id == family)).all()
        assert len(rows) >= 2 and all(row.revoked_at is not None for row in rows)


def test_token_expiration_and_session_revocation(auth_client):
    client, settings = auth_client
    body = _register(client)
    token = body["access_token"]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    # Force all active sessions to be expired and confirm access is refused.
    with SessionLocal() as session:
        for row in session.scalars(select(RefreshToken)):
            row.expires_at = utcnow() - timedelta(minutes=1)
        session.commit()
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    # New login, then explicit session revocation.
    fresh = _login(client).json()
    sid = fresh["session_id"]
    assert client.get("/api/auth/sessions", headers={"Authorization": f"Bearer {fresh['access_token']}"}).json()[0]["is_current"] is True
    revoke = client.delete(f"/api/auth/sessions/{sid}", headers={"Authorization": f"Bearer {fresh['access_token']}"})
    assert revoke.status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {fresh['access_token']}"}).status_code == 401


def test_logout_and_deactivated_account(auth_client):
    client, settings = auth_client
    body = _register(client)
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}).status_code == 401

    fresh = _login(client).json()
    admin_token = admin_headers(client, settings)
    deactivate = client.patch(
        "/api/auth/users/" + fresh["user"]["id"],
        json={"is_active": False},
        headers=admin_token,
    )
    assert deactivate.status_code == 200, deactivate.text
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {fresh['access_token']}"}).status_code == 401
    assert _login(client).status_code == 401


def admin_headers(client, settings=None) -> dict[str, str]:
    # Legacy API_KEY is empty in tests; bootstrap owner is reached via dev fallback
    # only when auth is disabled, so create an OWNER session via admin bootstrap.
    from app.core.tokens import ACCESS_TYPE, create_token
    from app.services.auth import ensure_bootstrap_owner

    from app.core.tokens import hash_token
    from app.db.base import new_uuid
    from app.models.user import RefreshToken

    settings = settings or get_settings()
    with SessionLocal() as session:
        owner = ensure_bootstrap_owner(session)
        sid = new_uuid()
        session.add(RefreshToken(
            id=sid, user_id=owner.id, family_id=sid,
            token_hash=hash_token("test-bootstrap-refresh"),
            expires_at=utcnow() + timedelta(hours=1),
        ))
        session.commit()
        token, _, _ = create_token(
            settings=settings, subject=owner.id, session_id=sid, token_type=ACCESS_TYPE,
            ttl_seconds=600, role=owner.role, token_version=owner.token_version,
        )
        return {"Authorization": f"Bearer {token}"}


def test_registration_disabled_by_default(db):
    settings = get_settings().model_copy(update={"registration_enabled": False, "api_key": ""})
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        with TestClient(app) as client:
            resp = client.post("/api/auth/register", json={
                "email": "x@example.com", "display_name": "X", "password": "Str0ng-Passphrase!2026"
            })
            assert resp.status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_password_change_and_reset_workflow(auth_client):
    client, settings = auth_client
    body = _register(client)
    token = body["access_token"]
    changed = client.post("/api/auth/change-password", json={
        "current_password": "Str0ng-Passphrase!2026",
        "new_password": "An0ther-Str0ng-Pass!2026",
    }, headers={"Authorization": f"Bearer {token}"})
    assert changed.status_code == 200, changed.text
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert _login(client, password="An0ther-Str0ng-Pass!2026").status_code == 200

    # Anonymous reset request never discloses whether the account exists.
    settings_off = get_settings().model_copy(update={"password_reset_enabled": False})
    app.dependency_overrides[get_settings] = lambda: settings_off
    assert client.post("/api/auth/password-reset/request", json={"email": "nobody@example.com"}).status_code == 202
    assert client.post("/api/auth/password-reset/request", json={"email": "researcher@example.com"}).status_code == 202
    app.dependency_overrides[get_settings] = lambda: settings

    # OWNER-created one-time reset token (out-of-band delivery architecture).
    issued = client.post(
        f"/api/auth/users/{body['user']['id']}/reset-token", headers=admin_headers(client, settings)
    )
    assert issued.status_code == 200, issued.text
    reset_token = issued.json()["reset_token"]
    assert client.post("/api/auth/password-reset/confirm", json={
        "token": reset_token, "new_password": "Rec0very-Str0ng-Pass!2026"
    }).status_code == 200
    assert client.post("/api/auth/password-reset/confirm", json={
        "token": reset_token, "new_password": "Rec0very-Str0ng-Pass!2026"
    }).status_code == 400
    assert _login(client, password="Rec0very-Str0ng-Pass!2026").status_code == 200


def test_production_configuration_fails_closed(db):
    settings = Settings(_env_file=None, environment="production", api_key="", auth_secret_key="", cors_origins="*")
    assert settings.auth_required is True
    assert settings.cors_origin_list == []
    assert settings.auth_cookie_secure_effective is True
    with pytest.raises(RuntimeError):
        _ = settings.effective_auth_secret_key


def test_project_vercel_preview_origins_allowed(db):
    from app.core.security import _cors_origin_allowed

    settings = get_settings()
    assert _cors_origin_allowed("https://marketpulseai.vercel.app", settings)
    assert _cors_origin_allowed("https://marketpulseai-gamma.vercel.app", settings)
    assert not _cors_origin_allowed("https://evil.vercel.app", settings)
    assert not _cors_origin_allowed("http://marketpulseai-gamma.vercel.app", settings)
