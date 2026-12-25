"""Per-account isolation: settings, watchlists and API keys are never shared
between accounts; OWNER (and only OWNER/ADMIN) can administer users."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import AuthContext
from app.main import app
from app.models.user import BOOTSTRAP_OWNER_ID, ApiToken, User

TEST_SECRET = "unit-test-only-secret-not-for-production-0123456789"
PASSWORD = "Str0ng-Passphrase!2026"


@pytest.fixture()
def iso_client(db):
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
    with TestClient(app) as client:
        yield client, settings
    app.dependency_overrides.clear()


def _register(client, email: str) -> dict:
    resp = client.post("/api/auth/register", json={"email": email, "display_name": email.split("@")[0], "password": PASSWORD})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return {"user": body["user"], "headers": {"Authorization": f"Bearer {body['access_token']}"}}


def _login(client, email: str) -> dict:
    resp = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_settings_watchlists_and_keys_isolated_per_account(iso_client, db):
    client, _settings = iso_client
    a = _register(client, "a@example.com")
    b = _register(client, "b@example.com")

    # Registration API keys are unique per account.
    rows = db.scalars(select(ApiToken).where(ApiToken.kind == "personal")).all()
    by_user = {row.user_id: row for row in rows}
    assert by_user[a["user"]["id"]].prefix != by_user[b["user"]["id"]].prefix

    # Notification preferences: A's change never reaches B.
    resp = client.put("/api/notifications/preferences", json={"min_priority": "CRITICAL", "min_confidence": 0.9}, headers=a["headers"])
    assert resp.status_code == 200, resp.text
    b_prefs = client.get("/api/notifications/preferences", headers=b["headers"])
    assert b_prefs.status_code == 200, b_prefs.text
    assert b_prefs.json()["min_priority"] == "HIGH"
    assert b_prefs.json()["min_confidence"] == 0.55

    # Generic per-user settings are isolated too.
    resp = client.put("/api/settings/ui", json={"value": {"theme": "a-theme"}}, headers=a["headers"])
    assert resp.status_code == 200, resp.text
    b_settings = client.get("/api/settings", headers=b["headers"])
    assert b_settings.status_code == 200, b_settings.text
    assert all(row["key"] != "ui" for row in b_settings.json())

    # Watchlists are isolated.
    created = client.post("/api/watchlists", json={"name": "A only list"}, headers=a["headers"])
    assert created.status_code in (200, 201), created.text
    b_lists = client.get("/api/watchlists", headers=b["headers"])
    assert b_lists.status_code == 200, b_lists.text
    assert all(row["name"] != "A only list" for row in b_lists.json())

    # Manual API keys: VIEWERs may create their own; lists never cross over.
    key_a = client.post("/api/auth/api-keys", json={"name": "A key", "scopes": ["read"], "expires_in_days": 30}, headers=a["headers"])
    assert key_a.status_code == 201, key_a.text
    a_names = [row["name"] for row in client.get("/api/auth/api-keys", headers=a["headers"]).json()]
    b_names = [row["name"] for row in client.get("/api/auth/api-keys", headers=b["headers"]).json()]
    assert "A key" in a_names and "A key" not in b_names
    assert "Registration key" in a_names and "Registration key" in b_names


def test_owner_admin_rights_and_viewer_denied(iso_client, db):
    client, _settings = iso_client
    a = _register(client, "boss@example.com")
    b = _register(client, "worker@example.com")

    # Plain VIEWER cannot administer users.
    assert client.get("/api/auth/users", headers=b["headers"]).status_code == 403

    # Promote A to OWNER in the store, re-login to get owner permissions.
    user = db.get(User, a["user"]["id"])
    user.role = "OWNER"
    db.commit()
    owner_headers = _login(client, "boss@example.com")

    users = client.get("/api/auth/users", headers=owner_headers)
    assert users.status_code == 200, users.text
    assert {row["email"] for row in users.json()} >= {"boss@example.com", "worker@example.com"}

    promoted = client.patch(f"/api/auth/users/{b['user']['id']}", json={"role": "RESEARCHER"}, headers=owner_headers)
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["role"] == "RESEARCHER"

    # Even the owner cannot deactivate their own account via the API.
    me = client.get("/api/auth/me", headers=owner_headers).json()
    assert client.patch(f"/api/auth/users/{me['user']['id']}", json={"is_active": False}, headers=owner_headers).status_code == 400


def test_owner_fallback_never_applies_to_userless_principals():
    from app.api.routes.telegram import _owner as telegram_owner
    from app.api.routes.user import _owner as user_owner

    orphan_key = AuthContext(kind="personal-key", scopes=frozenset(), user_id=None, auth_method="personal_api_key")
    for resolver in (user_owner, telegram_owner):
        with pytest.raises(HTTPException) as excinfo:
            resolver(orphan_key)
        assert excinfo.value.status_code == 403

    legacy = AuthContext(kind="app", scopes=frozenset({"app:read"}), user_id=None, auth_method="legacy_api_key")
    assert user_owner(legacy) == BOOTSTRAP_OWNER_ID
    assert telegram_owner(legacy) == BOOTSTRAP_OWNER_ID
