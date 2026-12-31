"""SEBI disclaimer: web per-login acknowledgement + daily Telegram delivery.

Web: acknowledgement binds to the refresh-token family, so it survives access
-token refresh (same login) but is required again on every fresh login, and
is isolated per account/session.

Telegram: one idempotent row per (user, calendar day in the recipient's
timezone); eligible = active account + linked DM + verified identity +
preferences enabled/not paused. Rate limits, API failures, blocked bots and
expired rows are exercised offline with a fake client.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import new_uuid
from app.main import app
from app.models.telegram import TelegramDisclaimerDelivery, TelegramIdentity, TelegramLink
from app.models.user import DisclaimerAcknowledgement, User
from app.services.disclaimer import TELEGRAM_DISCLAIMER_MESSAGE
from app.services.telegram import get_preferences
from app.services.telegram_client import TelegramError, TelegramRateLimited
from app.services.telegram_disclaimer import run_daily_disclaimer
from app.workers.scheduler import JOB_HANDLERS, JOB_INTERVALS

TEST_SECRET = "disclaimer-unit-test-secret-do-not-use-in-production-0123456789"
PASSWORD = "Str0ng-Passphrase!2026"
# 2026-01-05 03:00 UTC == 08:30 IST (after the 08:00 IST disclaimer time).
DUE_NOW = datetime(2026, 1, 5, 3, 0, tzinfo=timezone.utc)


@pytest.fixture()
def auth_client(db):
    settings = get_settings().model_copy(
        update={
            "registration_enabled": True,
            "auth_secret_key": TEST_SECRET,
            "api_key": "",
            "rate_limit_enabled": False,
            "cookie_auth_enabled": True,
            "telegram_bot_token": "123456:dummy-test-token-not-real-0000",
        }
    )
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as client:
        yield client, settings
    app.dependency_overrides.clear()


def _register(client, email="researcher@example.com"):
    resp = client.post(
        "/api/auth/register",
        json={"email": email, "display_name": "Res", "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _login(client, email="researcher@example.com"):
    resp = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _me(client, access_token):
    resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _status(client, access_token):
    resp = client.get(
        "/api/auth/disclaimer/status", headers={"Authorization": f"Bearer {access_token}"}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _ack(client, access_token):
    resp = client.post(
        "/api/auth/disclaimer/acknowledge",
        json={"acknowledged": True},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


# --------------------------------------------------------------------------- #
# Web acknowledgement
# --------------------------------------------------------------------------- #


def test_new_login_requires_acknowledgement(auth_client, db):
    client, _ = auth_client
    body = _register(client)
    assert _me(client, body["access_token"])["disclaimer_acknowledged"] is False
    assert _status(client, body["access_token"]) == {
        "acknowledged": False,
        "required": True,
        "disclaimer_version": "1",
    }
    assert _ack(client, body["access_token"])["acknowledged"] is True
    assert _me(client, body["access_token"])["disclaimer_acknowledged"] is True
    # Idempotent: a second acknowledgement does not create a second row.
    assert _ack(client, body["access_token"])["acknowledged"] is True
    rows = db.scalars(select(DisclaimerAcknowledgement)).all()
    assert len(rows) == 1
    assert rows[0].acknowledged_at is not None


def test_acknowledgement_survives_refresh_but_not_new_login(auth_client):
    client, _ = auth_client
    body = _register(client)
    _ack(client, body["access_token"])
    # Access-token refresh keeps the same login family: no re-prompt.
    refreshed = client.post("/api/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    assert _me(client, refreshed.json()["access_token"])["disclaimer_acknowledged"] is True
    assert _status(client, refreshed.json()["access_token"])["acknowledged"] is True
    # Logout + fresh login is a new family: disclaimer required again.
    client.post("/api/auth/logout")
    fresh = _login(client)
    assert _me(client, fresh["access_token"])["disclaimer_acknowledged"] is False


def test_acknowledgement_isolated_per_account_and_session(auth_client):
    client, _ = auth_client
    first = _register(client, "one@example.com")
    _ack(client, first["access_token"])
    # Second concurrent login (own family) for the SAME account: still pending.
    second = _login(client, "one@example.com")
    assert _me(client, first["access_token"])["disclaimer_acknowledged"] is True
    assert _me(client, second["access_token"])["disclaimer_acknowledged"] is False
    # Different account: pending regardless of the first account's ack.
    other = _register(client, "two@example.com")
    assert _me(client, other["access_token"])["disclaimer_acknowledged"] is False


def test_acknowledge_requires_explicit_true_and_session(auth_client):
    client, _ = auth_client
    body = _register(client)
    bad = client.post(
        "/api/auth/disclaimer/acknowledge",
        json={"acknowledged": False},
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )
    assert bad.status_code == 422
    with TestClient(app) as anon_client:
        anon = anon_client.get("/api/auth/disclaimer/status")
    assert anon.status_code == 401


def test_telegram_disclaimer_message_is_exact():
    assert TELEGRAM_DISCLAIMER_MESSAGE == (
        "⚖️ *MARKETPULSEAI – IMPORTANT DISCLAIMER*\n"
        "\n"
        "We are not registered with the Securities and Exchange Board of India (SEBI) as an "
        "Investment Adviser or Research Analyst.\n"
        "\n"
        "The information provided herein is for general informational and educational purposes "
        "only and does not constitute investment advice, research recommendations, or an offer "
        "or solicitation to buy, sell, or hold any securities or financial instruments.\n"
        "\n"
        "Please consult a SEBI-registered professional before making any investment decisions.\n"
        "\n"
        "*MarketPulseAI is a research and informational platform. All investment decisions "
        "remain your own responsibility.*"
    )


# --------------------------------------------------------------------------- #
# Telegram daily delivery
# --------------------------------------------------------------------------- #


class FakeClient:
    configured = True

    def __init__(self, failures=None):
        self.sent: list[tuple[str, str, str | None]] = []
        self.failures = list(failures or [])

    async def send_message(self, chat_id, text, *, parse_mode="HTML"):
        if self.failures:
            raise self.failures.pop(0)
        self.sent.append((str(chat_id), text, parse_mode))
        return {"message_id": len(self.sent)}


def _user(db, email, *, active=True):
    user = User(
        id=new_uuid(),
        email=email,
        password_hash="!disabled",
        display_name="T",
        role="VIEWER",
        is_active=active,
        is_verified=True,
    )
    db.add(user)
    db.flush()
    return user


def _subscribe(db, user, *, chat_id="111", verified=True, linked=True, tz="Asia/Kolkata", **pref):
    # telegram_identities.telegram_user_id is globally unique in this schema.
    tg_id = str(9_000_000 + (abs(hash(user.email)) % 900_000))
    link = TelegramLink(
        user_id=user.id, chat_id=chat_id, telegram_user_id=tg_id,
        status="linked" if linked else "unlinked",
    )
    db.add(link)
    if verified is True:
        db.add(TelegramIdentity(user_id=user.id, telegram_user_id=tg_id, status="verified"))
    elif verified == "revoked":
        db.add(TelegramIdentity(user_id=user.id, telegram_user_id=tg_id, status="revoked"))
    prefs = get_preferences(db, user.id)
    prefs.timezone = tz
    for key, value in pref.items():
        setattr(prefs, key, value)
    db.commit()
    return link


def _run(db, settings, client, now=DUE_NOW):
    return asyncio.run(run_daily_disclaimer(db, settings, client, now=now))


@pytest.fixture()
def tg_settings(db):
    return get_settings().model_copy(
        update={"telegram_bot_token": "123456:dummy-test-token-not-real-0000", "telegram_max_send_attempts": 3}
    )


def test_daily_delivery_sent_once_and_idempotent(db, tg_settings):
    user = _user(db, "eligible@example.com")
    _subscribe(db, user)
    fake = FakeClient()
    result = _run(db, tg_settings, fake)
    assert result["sent"] == 1 and result["created"] == 1
    assert fake.sent == [("111", TELEGRAM_DISCLAIMER_MESSAGE, "Markdown")]
    row = db.scalar(select(TelegramDisclaimerDelivery))
    assert row.status == "sent" and row.attempts == 1 and row.sent_at is not None
    assert row.delivery_date == date(2026, 1, 5)
    assert row.telegram_user_id and row.provider_message_id == "1"
    # Restart / second scheduler run the same day: no duplicate row or send.
    again = _run(db, tg_settings, fake, now=DUE_NOW + timedelta(hours=2))
    assert again["created"] == 0 and again["sent"] == 0
    assert len(fake.sent) == 1
    assert len(db.scalars(select(TelegramDisclaimerDelivery)).all()) == 1
    # Next calendar day: exactly one more.
    nxt = _run(db, tg_settings, fake, now=DUE_NOW + timedelta(days=1))
    assert nxt["created"] == 1 and nxt["sent"] == 1
    assert len(fake.sent) == 2


def test_not_due_before_disclaimer_time(db, tg_settings):
    user = _user(db, "early@example.com")
    _subscribe(db, user)
    fake = FakeClient()
    result = _run(db, tg_settings, fake, now=datetime(2026, 1, 5, 1, 0, tzinfo=timezone.utc))  # 06:30 IST
    assert result["sent"] == 0 and result["not_due"] == 1
    assert fake.sent == []
    assert db.scalar(select(TelegramDisclaimerDelivery)) is None


def test_ineligible_recipients_are_skipped(db, tg_settings):
    cases = [
        ("unverified@example.com", dict(verified=False), True),
        ("revoked@example.com", dict(verified="revoked"), True),
        ("inactive@example.com", dict(), False),
        ("unlinked@example.com", dict(linked=False), True),
        ("paused@example.com", dict(paused=True), True),
        ("disabled@example.com", dict(enabled=False), True),
    ]
    for email, kwargs, active in cases:
        user = _user(db, email, active=active)
        _subscribe(db, user, chat_id=f"chat-{email}", **kwargs)
    fake = FakeClient()
    result = _run(db, tg_settings, fake)
    assert result["sent"] == 0 and result["created"] == 0
    assert fake.sent == []
    assert db.scalars(select(TelegramDisclaimerDelivery)).all() == []


def test_rate_limit_defers_then_retry_succeeds(db, tg_settings):
    user = _user(db, "limited@example.com")
    _subscribe(db, user)
    fake = FakeClient(failures=[TelegramRateLimited("slow down", retry_after=5)])
    first = _run(db, tg_settings, fake)
    assert first["deferred"] == 1 and first["sent"] == 0
    row = db.scalar(select(TelegramDisclaimerDelivery))
    assert row.status == "pending" and row.attempts == 1 and row.last_error
    row.scheduled_for = DUE_NOW - timedelta(minutes=1)
    db.commit()
    second = _run(db, tg_settings, fake, now=DUE_NOW + timedelta(minutes=10))
    assert second["sent"] == 1
    assert len(fake.sent) == 1
    db.refresh(row)
    assert row.status == "sent" and row.attempts == 2


def test_api_failures_backoff_then_fail_and_blocked_is_terminal(db, tg_settings):
    user = _user(db, "failing@example.com")
    _subscribe(db, user, chat_id="222")
    fake = FakeClient(failures=[TelegramError("503 unavailable")] * 3)
    for _ in range(3):
        result = _run(db, tg_settings, fake)
        row = db.scalar(select(TelegramDisclaimerDelivery))
        if row.status == "pending":
            row.scheduled_for = DUE_NOW - timedelta(minutes=1)
            db.commit()
    assert result["failed"] == 1
    db.refresh(row)
    assert row.status == "failed" and row.attempts == 3 and "503" in (row.last_error or "")
    assert fake.sent == []

    blocked_user = _user(db, "blocked@example.com")
    _subscribe(db, blocked_user, chat_id="333")
    blocked_fake = FakeClient(failures=[TelegramError("403 Forbidden: bot was blocked by the user")])
    _run(db, tg_settings, blocked_fake, now=DUE_NOW + timedelta(hours=1))
    rows = db.scalars(select(TelegramDisclaimerDelivery).where(TelegramDisclaimerDelivery.user_id == blocked_user.id)).all()
    assert len(rows) == 1 and rows[0].status == "failed" and rows[0].attempts == 1


def test_per_user_timezone_controls_due_and_date(db, tg_settings):
    ny_user = _user(db, "newyork@example.com")
    _subscribe(db, ny_user, chat_id="444", tz="America/New_York")
    ist_user = _user(db, "india@example.com")
    _subscribe(db, ist_user, chat_id="555")
    fake = FakeClient()
    # 12:00 UTC = 17:30 IST (due, 2026-01-05) but 07:00 EST (not yet due in New York).
    result = _run(db, tg_settings, fake, now=datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc))
    assert result["sent"] == 1 and fake.sent[0][0] == "555"
    rows = db.scalars(select(TelegramDisclaimerDelivery)).all()
    assert [r.delivery_date for r in rows] == [date(2026, 1, 5)]


def test_expired_row_is_not_sent_stale(db, tg_settings):
    user = _user(db, "stale@example.com")
    link = _subscribe(db, user)
    stale = TelegramDisclaimerDelivery(
        user_id=user.id, link_id=link.id, chat_id="111", telegram_user_id=link.telegram_user_id,
        delivery_date=date(2026, 1, 4), timezone="Asia/Kolkata", disclaimer_version="1",
        status="pending", attempts=1, scheduled_for=DUE_NOW - timedelta(days=1),
    )
    db.add(stale)
    db.commit()
    fake = FakeClient()
    result = _run(db, tg_settings, fake)
    assert result["expired"] == 1 and result["sent"] == 1  # today's fresh row still sends
    assert len(fake.sent) == 1
    db.refresh(stale)
    assert stale.status == "failed" and "expired" in (stale.last_error or "")


def test_multiple_accounts_sharing_chat_each_get_own_row(db, tg_settings):
    one = _user(db, "one-sub@example.com")
    two = _user(db, "two-sub@example.com")
    _subscribe(db, one, chat_id="shared-chat")
    _subscribe(db, two, chat_id="shared-chat")
    fake = FakeClient()
    result = _run(db, tg_settings, fake)
    assert result["sent"] == 2
    rows = db.scalars(select(TelegramDisclaimerDelivery)).all()
    assert {r.user_id for r in rows} == {one.id, two.id}


def test_scheduler_registration(db):
    assert "telegram_daily_disclaimer" in JOB_HANDLERS
    assert "telegram_daily_disclaimer" in JOB_INTERVALS


def test_time_boundary_parsing():
    from app.services.telegram_disclaimer import _parse_hhmm

    assert _parse_hhmm("08:00") == time(8, 0)
    assert _parse_hhmm("bad") == time(8, 0)
    assert _parse_hhmm(None) == time(8, 0)
