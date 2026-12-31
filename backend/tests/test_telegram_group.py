"""Centralized Telegram group: verification, join approval, group delivery."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.base import utcnow
from app.main import app
from app.models.telegram import TelegramGroupDelivery, TelegramIdentity, TelegramMembership
from app.models.user import Notification, User
from app.services.telegram import (
    TelegramVerificationError,
    create_verification_code,
    get_identity_for_user,
    redeem_verification_code,
)
from app.services.telegram_client import TelegramError
from app.services.telegram_commands import handle_update
from app.services.telegram_dispatch import enqueue_for_notification, process_group_pending

TEST_SECRET = "telegram-group-test-secret-do-not-use-0123456789"
PASSWORD = "Str0ng-Passphrase!2026"
GROUP_ID = "-100999"


def tg_settings(**overrides):
    values = {
        "registration_enabled": True,
        "auth_secret_key": TEST_SECRET,
        "api_key": "",
        "rate_limit_enabled": False,
        "telegram_bot_token": "999999:central-bot-token-for-tests-0000",
        "telegram_webhook_secret": "central-webhook-secret",
        "telegram_group_chat_id": GROUP_ID,
        "telegram_verification_secret": "verification-pepper-for-tests",
        "telegram_bot_username": "MarketPulseAI_Bot",
    }
    values.update(overrides)
    return get_settings().model_copy(update=values)


class FakeBot:
    configured = True

    def __init__(self, *, fail_first: bool = False):
        self.sent: list[tuple[str, str]] = []
        self.invites: list[dict] = []
        self.revoked_invites: list[tuple[str, str]] = []
        self.approved: list[tuple[str, str]] = []
        self.declined: list[tuple[str, str]] = []
        self.fail_first = fail_first
        self._failures_left = 1 if fail_first else 0

    async def send_message(self, chat_id, text, *, parse_mode="HTML"):
        if self._failures_left:
            self._failures_left -= 1
            raise TelegramError("temporary failure")
        self.sent.append((str(chat_id), text))
        return {"message_id": len(self.sent)}

    async def create_chat_invite_link(self, chat_id, *, expire_date=None, member_limit=None, creates_join_request=False, name=None):
        self.invites.append({"chat_id": chat_id, "creates_join_request": creates_join_request, "member_limit": member_limit})
        return {"invite_link": "https://t.me/+test-invite-abc"}

    async def approve_chat_join_request(self, chat_id, user_id):
        self.approved.append((str(chat_id), str(user_id)))
        return True

    async def decline_chat_join_request(self, chat_id, user_id):
        self.declined.append((str(chat_id), str(user_id)))
        return True

    async def revoke_chat_invite_link(self, chat_id, invite_link):
        self.revoked_invites.append((str(chat_id), invite_link))
        return True

    async def ban_chat_member(self, chat_id, user_id):
        return True

    async def unban_chat_member(self, chat_id, user_id):
        return True

    async def get_me(self):
        return {"username": "MarketPulseAI_Bot"}


def _msg(chat_id: int, text: str, *, sender_id: int | None = None, username: str = "tester") -> dict:
    return {
        "update_id": 42,
        "message": {
            "message_id": 1,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": sender_id or chat_id + 5000, "username": username},
            "text": text,
            "date": 1,
        },
    }


def _join_request(chat_id: int, telegram_user_id: int) -> dict:
    return {
        "update_id": 43,
        "chat_join_request": {
            "chat": {"id": chat_id, "type": "supergroup"},
            "from": {"id": telegram_user_id, "username": "joiner"},
            "date": 1,
        },
    }


def _make_user(db, email: str) -> User:
    user = User(email=email, password_hash="x", role="VIEWER", is_active=True)
    db.add(user)
    db.commit()
    return user


def test_verification_valid_reused_expired_and_bound(seeded_db):
    db = seeded_db
    settings = tg_settings()
    user = _make_user(db, "verify-me@example.com")
    code, _exp = create_verification_code(db, user.id, settings)
    db.commit()

    identity = redeem_verification_code(db, settings, telegram_user_id="555001", username="v", code=code)
    db.commit()
    assert identity.user_id == user.id and identity.telegram_user_id == "555001"

    # Reused code is rejected.
    with pytest.raises(TelegramVerificationError):
        redeem_verification_code(db, settings, telegram_user_id="555001", username="v", code=code)
    db.rollback()

    # Expired code is rejected.
    code2, _ = create_verification_code(db, user.id, settings)
    row = db.scalar(__import__("sqlalchemy").select(__import__("app.models.telegram", fromlist=["TelegramVerification"]).TelegramVerification).where(__import__("app.models.telegram", fromlist=["TelegramVerification"]).TelegramVerification.user_id == user.id, __import__("app.models.telegram", fromlist=["TelegramVerification"]).TelegramVerification.used_at.is_(None)))
    row.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    with pytest.raises(TelegramVerificationError):
        redeem_verification_code(db, settings, telegram_user_id="555002", username="w", code=code2)
    db.rollback()

    # Same telegram identity cannot silently bind to a second account.
    other = _make_user(db, "second@example.com")
    code3, _ = create_verification_code(db, other.id, settings)
    db.commit()
    with pytest.raises(TelegramVerificationError, match="different MarketPulse account"):
        redeem_verification_code(db, settings, telegram_user_id="555001", username="v", code=code3)
    db.rollback()
    assert get_identity_for_user(db, other.id) is None


def _patch_invite_email(monkeypatch):
    """Secure design: the invite link goes only to the account email, never chat."""
    sent_emails: list[dict] = []

    def _send(settings, *, to, invite_link, expires_minutes=10):
        sent_emails.append({"to": to, "invite_link": invite_link, "expires_minutes": expires_minutes})
        return True

    monkeypatch.setattr("app.services.email.send_group_invite_email", _send)
    return sent_emails


def test_start_code_verifies_and_creates_invite(seeded_db, monkeypatch):
    db = seeded_db
    settings = tg_settings()
    emails = _patch_invite_email(monkeypatch)
    user = _make_user(db, "joiner@example.com")
    code, _ = create_verification_code(db, user.id, settings)
    db.commit()
    fake = FakeBot()
    asyncio.run(handle_update(db, settings, fake, _msg(777001, f"/start {code}", sender_id=777001)))
    db.commit()
    identity = get_identity_for_user(db, user.id)
    assert identity is not None and identity.telegram_user_id == "777001"
    assert fake.invites and fake.invites[0]["creates_join_request"] is True
    # Link delivered by email only; the chat reply confirms without leaking it.
    assert emails and emails[0]["invite_link"] == "https://t.me/+test-invite-abc"
    assert any("Verified" in text and "sent to your registered email" in text for _chat, text in fake.sent)
    assert not any("t.me/+test-invite-abc" in text for _chat, text in fake.sent)
    membership = db.scalar(__import__("sqlalchemy").select(TelegramMembership).where(TelegramMembership.user_id == user.id))
    assert membership is not None and membership.status == "invited"
    assert membership.invite_link == "https://t.me/+test-invite-abc"


def test_join_request_approved_only_for_verified_active(seeded_db, monkeypatch):
    db = seeded_db
    settings = tg_settings()
    _patch_invite_email(monkeypatch)
    user = _make_user(db, "member@example.com")
    code, _ = create_verification_code(db, user.id, settings)
    db.commit()
    fake = FakeBot()
    asyncio.run(handle_update(db, settings, fake, _msg(888001, code, sender_id=888001)))
    db.commit()
    assert get_identity_for_user(db, user.id) is not None

    # Verified identity is approved and recorded as joined.
    asyncio.run(handle_update(db, settings, fake, _join_request(int(GROUP_ID), 888001)))
    db.commit()
    assert fake.approved == [(GROUP_ID, "888001")]
    membership = db.scalar(__import__("sqlalchemy").select(TelegramMembership).where(TelegramMembership.user_id == user.id))
    assert membership.status == "joined" and membership.joined_at is not None

    # Unverified telegram user is declined.
    asyncio.run(handle_update(db, settings, fake, _join_request(int(GROUP_ID), 424242)))
    db.commit()
    assert (GROUP_ID, "424242") in fake.declined

    # Suspended account loses eligibility: new join request declined.
    user.is_active = False
    db.commit()
    membership.status = "invited"
    db.commit()
    asyncio.run(handle_update(db, settings, fake, _join_request(int(GROUP_ID), 888001)))
    db.commit()
    assert fake.declined[-1] == (GROUP_ID, "888001")


def test_group_delivery_classification_dedup_and_retry(seeded_db):
    db = seeded_db
    settings = tg_settings()
    user = _make_user(db, "group-owner@example.com")

    def _notif(key: str, trigger: str, priority: str = "LOW") -> Notification:
        row = Notification(
            user_id=user.id, title="AAPL beats estimates", body="Earnings moved the stock.",
            priority=priority, channel="dashboard", status="sent", dedup_key=key,
            meta={"trigger": trigger},
        )
        db.add(row)
        db.commit()
        return row

    public = _notif("g1", "event", priority="LOW")
    private = _notif("g2", "watchlist_price_move", priority="CRITICAL")

    enqueue_for_notification(db, settings, public)
    enqueue_for_notification(db, settings, public)  # dedup: still one group row
    enqueue_for_notification(db, settings, private)
    db.commit()

    rows = db.scalars(__import__("sqlalchemy").select(TelegramGroupDelivery)).all()
    assert len(rows) == 1 and rows[0].notification_id == public.id and rows[0].priority == "LOW"

    fake = FakeBot(fail_first=True)
    first = asyncio.run(process_group_pending(db, settings, fake, limit=5))
    assert first["deferred"] == 1 and fake.sent == []
    rows[0].scheduled_for = utcnow()
    db.commit()
    second = asyncio.run(process_group_pending(db, settings, fake, limit=5))
    assert second["sent"] == 1
    assert fake.sent and fake.sent[0][0] == GROUP_ID
    assert "LOW" in fake.sent[0][1] and "AAPL beats estimates" in fake.sent[0][1]


@pytest.fixture()
def group_client(db):
    settings = tg_settings()
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as client:
        yield client, settings
    app.dependency_overrides.clear()


def test_verification_endpoints_and_admin_overview(group_client):
    client, _settings = group_client
    resp = client.post("/api/auth/register", json={"email": "flow@example.com", "display_name": "Flow", "password": PASSWORD})
    assert resp.status_code == 201, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}

    status = client.get("/api/telegram/status", headers=headers).json()
    assert status["identity_verified"] is False
    assert client.post("/api/telegram/group-invite", json={}, headers=headers).status_code == 403

    code_resp = client.post("/api/telegram/verification-code", json={}, headers=headers)
    assert code_resp.status_code == 200, code_resp.text
    assert code_resp.json()["code"]

    # Ordinary users cannot read the admin telegram overview.
    assert client.get("/api/telegram/admin/overview", headers=headers).status_code == 403
