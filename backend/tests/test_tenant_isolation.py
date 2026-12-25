"""Tenant isolation: per-account provider credentials (encrypted, masked),
per-account Telegram bots, and platform-owner bootstrap/protection."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.main import app
from app.models.telegram import TelegramBotConfig
from app.models.user import ProviderCredential, User
from app.services import telegram_client as telegram_client_module
from app.services.auth import promote_platform_owner
from app.services.credentials import decrypt_credential, resolve_provider_key

TEST_SECRET = "unit-test-only-secret-not-for-production-0123456789"
PASSWORD = "Str0ng-Passphrase!2026"


@pytest.fixture()
def tenant_client(db):
    settings = get_settings().model_copy(update={
        "registration_enabled": True,
        "password_reset_enabled": True,
        "auth_secret_key": TEST_SECRET,
        "auth_cookie_samesite": "lax",
        "cookie_auth_enabled": True,
        "api_key": "",
        "rate_limit_enabled": False,
        "telegram_bot_token": "999999:platform-bot-token-for-tests-000",
        "telegram_webhook_secret": "platform-webhook-secret",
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


def test_provider_credentials_isolated_encrypted_and_masked(tenant_client, db):
    client, settings = tenant_client
    a = _register(client, "cred-a@example.com")
    b = _register(client, "cred-b@example.com")

    created = client.post(
        "/api/credentials",
        json={"provider": "alpha_vantage", "label": "default", "value": "AAAA-secret-for-a"},
        headers=a["headers"],
    )
    assert created.status_code == 201, created.text
    assert "AAAA-secret-for-a" not in created.text
    assert created.json()["masked_hint"].endswith("r-a")

    created_b = client.post(
        "/api/credentials",
        json={"provider": "alpha_vantage", "label": "default", "value": "BBBB-secret-for-b"},
        headers=b["headers"],
    )
    assert created_b.status_code == 201, created_b.text

    # Stored encrypted, resolvable only for the owning account.
    row_a = db.scalar(select(ProviderCredential).where(ProviderCredential.user_id == a["user"]["id"]))
    assert "AAAA-secret-for-a" not in row_a.encrypted_value
    assert decrypt_credential(settings, row_a.encrypted_value) == "AAAA-secret-for-a"
    assert resolve_provider_key(db, settings, "alpha_vantage", user_id=a["user"]["id"]) == "AAAA-secret-for-a"
    assert resolve_provider_key(db, settings, "alpha_vantage", user_id=b["user"]["id"]) == "BBBB-secret-for-b"
    assert resolve_provider_key(db, settings, "finnhub", user_id=a["user"]["id"]) is None

    # Lists are masked and scoped.
    a_list = client.get("/api/credentials", headers=a["headers"]).json()
    assert [row["provider"] for row in a_list] == ["alpha_vantage"]
    assert all("secret" not in str(row) for row in a_list)

    # Updating A never changes B; B cannot read/update/delete A's row.
    cred_a_id = a_list[0]["id"]
    upd = client.put(f"/api/credentials/{cred_a_id}", json={"value": "AAAA-rotated-value"}, headers=a["headers"])
    assert upd.status_code == 200, upd.text
    db.expire_all()
    assert resolve_provider_key(db, settings, "alpha_vantage", user_id=b["user"]["id"]) == "BBBB-secret-for-b"
    assert resolve_provider_key(db, settings, "alpha_vantage", user_id=a["user"]["id"]) == "AAAA-rotated-value"
    assert client.put(f"/api/credentials/{cred_a_id}", json={"value": "hijacked"}, headers=b["headers"]).status_code == 404
    assert client.delete(f"/api/credentials/{cred_a_id}", headers=b["headers"]).status_code == 404
    assert client.post(f"/api/credentials/{cred_a_id}/validate", headers=b["headers"]).status_code == 404

    # Owner can validate + delete their own.
    validated = client.post(f"/api/credentials/{cred_a_id}/validate", headers=a["headers"])
    assert validated.status_code == 200 and validated.json()["last_validated_at"]
    assert client.delete(f"/api/credentials/{cred_a_id}", headers=a["headers"]).status_code == 200
    assert resolve_provider_key(db, settings, "alpha_vantage", user_id=a["user"]["id"]) is None


def test_personal_telegram_bot_isolated_per_account(tenant_client, db, monkeypatch):
    client, settings = tenant_client
    a = _register(client, "tg-a@example.com")
    b = _register(client, "tg-b@example.com")

    async def fake_get_me(self):
        return {"username": "account_a_bot"}

    monkeypatch.setattr(telegram_client_module.HttpxTelegramClient, "get_me", fake_get_me)

    token_a = "111111:account-a-bot-token-00000001"
    resp = client.post("/api/telegram/bot-token", json={"token": token_a}, headers=a["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["personal_configured"] is True
    assert body["bot_username"] == "account_a_bot"
    assert body["webhook_secret"]

    # Encrypted at rest, scoped to A only.
    row = db.scalar(select(TelegramBotConfig).where(TelegramBotConfig.user_id == a["user"]["id"]))
    assert row is not None and token_a not in row.encrypted_token
    assert db.scalar(select(TelegramBotConfig).where(TelegramBotConfig.user_id == b["user"]["id"])) is None

    status_a = client.get("/api/telegram/status", headers=a["headers"]).json()
    status_b = client.get("/api/telegram/status", headers=b["headers"]).json()
    assert status_a["personal_bot_configured"] is True and status_a["using_platform_bot"] is False
    assert status_b["personal_bot_configured"] is False and status_b["using_platform_bot"] is True

    # Removing A's bot leaves B (platform) untouched and A falls back.
    removed = client.delete("/api/telegram/bot-token", headers=a["headers"])
    assert removed.status_code == 200, removed.text
    assert client.get("/api/telegram/status", headers=a["headers"]).json()["personal_bot_configured"] is False


def test_platform_owner_bootstrap_idempotent_and_protected(tenant_client, db):
    client, _settings = tenant_client
    owner_acc = _register(client, "patelhet.0507@gmail.com")
    other = _register(client, "someone@example.com")

    # Bootstrap promotes the existing account; running twice changes nothing.
    promoted = promote_platform_owner(db, "PatelHet.0507@Gmail.com")
    db.commit()
    assert promoted is not None and promoted.id == owner_acc["user"]["id"]
    again = promote_platform_owner(db, "patelhet.0507@gmail.com")
    db.commit()
    assert again.id == promoted.id
    assert db.scalar(select(User).where(User.email == "patelhet.0507@gmail.com")).role == "SUPERADMIN"
    assert db.scalar(select(User).where(User.email == "patelhet.0507@gmail.com")).is_platform_owner is True

    # Missing account: bootstrap refuses to create one.
    assert promote_platform_owner(db, "ghost@example.com") is None
    db.rollback()

    owner_headers = _login(client, "patelhet.0507@gmail.com")
    # Even the platform owner cannot demote/deactivate themselves via API.
    assert client.patch(
        f"/api/auth/users/{owner_acc['user']['id']}", json={"is_active": False}, headers=owner_headers
    ).status_code == 400
    assert client.patch(
        f"/api/auth/users/{owner_acc['user']['id']}", json={"role": "VIEWER"}, headers=owner_headers
    ).status_code == 400
    # Ordinary users cannot assign SUPERADMIN or touch the owner.
    assert client.patch(
        f"/api/auth/users/{other['user']['id']}", json={"role": "SUPERADMIN"}, headers=other["headers"]
    ).status_code == 403
    assert client.post(
        "/api/auth/users",
        json={"email": "newbie@example.com", "display_name": "N", "password": PASSWORD, "role": "SUPERADMIN"},
        headers=other["headers"],
    ).status_code == 403
