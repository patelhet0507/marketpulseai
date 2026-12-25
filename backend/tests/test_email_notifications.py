"""Email notifications: login/registration/API-key alerts, per-user toggles and notifier emails."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.main import app
from app.models.user import ApiToken, User
from app.services import email as email_service

TEST_SECRET = "unit-test-only-secret-not-for-production-0123456789"
PASSWORD = "Str0ng-Passphrase!2026"


@pytest.fixture()
def mail_client(db, monkeypatch):
    settings = get_settings().model_copy(update={
        "registration_enabled": True,
        "password_reset_enabled": True,
        "auth_secret_key": TEST_SECRET,
        "auth_cookie_samesite": "lax",
        "cookie_auth_enabled": True,
        "api_key": "",
        "rate_limit_enabled": False,
        # Pretend SMTP is configured; delivery itself is captured below.
        "smtp_host": "smtp.example.com",
        "smtp_user": "smtp-user",
        "smtp_password": "smtp-pass",
        "smtp_from": "MarketPulse <noreply@example.com>",
    })
    sent: list[dict] = []

    def fake_send(settings_, *, to, subject, text):
        sent.append({"to": to, "subject": subject, "text": text})
        return True

    monkeypatch.setattr(email_service, "send_email", fake_send)
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as client:
        yield client, settings, sent
    app.dependency_overrides.clear()


def _register(client, email="notify@example.com"):
    resp = client.post("/api/auth/register", json={"email": email, "display_name": "Notify", "password": PASSWORD})
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_registration_sends_welcome_with_unique_api_key(mail_client, db):
    client, _settings, sent = mail_client
    _register(client)
    welcome = [m for m in sent if m["subject"] == "Welcome to MarketPulse AI - your API key"]
    assert len(welcome) == 1
    token = next(word for word in welcome[0]["text"].split() if word.startswith("mpk_"))
    row = db.scalar(select(ApiToken).where(ApiToken.user_id.is_not(None), ApiToken.kind == "personal"))
    assert row is not None and row.prefix == token[:12]
    assert row.scopes == ["read", "app:read"]


def test_login_email_and_toggle(mail_client):
    client, _settings, sent = mail_client
    _register(client)
    sent.clear()
    resp = client.post("/api/auth/login", json={"email": "notify@example.com", "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    csrf = {"X-CSRF-Token": resp.json()["csrf_token"]}
    logins = [m for m in sent if m["subject"] == "MarketPulse AI sign-in alert"]
    assert len(logins) == 1 and logins[0]["to"] == "notify@example.com"

    prefs = client.get("/api/auth/email-notifications")
    assert prefs.status_code == 200, prefs.text
    assert prefs.json()["email_configured"] is True
    assert prefs.json()["events"]["login"] is True

    updated = client.put("/api/auth/email-notifications", json={"events": {"login": False}}, headers=csrf)
    assert updated.status_code == 200, updated.text
    assert updated.json()["events"]["login"] is False

    sent.clear()
    resp = client.post("/api/auth/login", json={"email": "notify@example.com", "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    assert [m for m in sent if m["subject"] == "MarketPulse AI sign-in alert"] == []


def test_api_key_creation_emails_user_and_notifiers(mail_client, db):
    client, _settings, sent = mail_client
    body = _register(client)
    # VIEWERs cannot manage keys manually; promote so the create endpoint is reachable.
    user = db.scalar(select(User).where(User.email == "notify@example.com"))
    user.role = "OWNER"
    db.commit()
    login = client.post("/api/auth/login", json={"email": "notify@example.com", "password": PASSWORD})
    assert login.status_code == 200, login.text
    csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
    updated = client.put(
        "/api/auth/email-notifications",
        json={"notifier_emails": ["ops@example.com"]},
        headers=csrf,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["notifier_emails"] == ["ops@example.com"]

    sent.clear()
    created = client.post("/api/auth/api-keys", json={"name": "My key", "scopes": ["read"], "expires_in_days": 30}, headers=csrf)
    assert created.status_code == 201, created.text
    token = created.json()["token"]
    emails = [m for m in sent if m["subject"] == "MarketPulse AI API key created"]
    assert {m["to"] for m in emails} == {"notify@example.com", "ops@example.com"}
    assert all(token in m["text"] for m in emails)

    # Unknown event toggles are rejected.
    bad = client.put("/api/auth/email-notifications", json={"events": {"nope": True}}, headers=csrf)
    assert bad.status_code == 400
