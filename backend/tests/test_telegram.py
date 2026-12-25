"""Telegram bot: linking, isolation, commands, dispatch, webhook (offline).

All Telegram API traffic goes through FakeTelegramClient; no real messages
are sent and the bot token in fixtures is a dummy test value. Pins the
security rules: hashed single-use codes, linked-chat-only commands,
per-user scoping, preference suppression, dedup/cooldown/quiet hours,
429 back-off, and webhook secret + replay validation.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import Settings, get_settings
from app.core.security import BOOTSTRAP_OWNER_ID
from app.main import app
from app.models.market import Instrument
from app.models.telegram import TelegramDelivery, TelegramLinkCode
from app.models.user import Notification, User, Watchlist, WatchlistItem
from app.services.telegram import (
    TelegramLinkError,
    create_link_code,
    format_message,
    get_link_for_user,
    get_preferences,
    redeem_link_code,
    split_message,
)
from app.services.telegram_client import (
    HttpxTelegramClient,
    TelegramError,
    TelegramRateLimited,
    TelegramUnavailable,
)
from app.services.telegram_commands import handle_update
from app.services.telegram_dispatch import (
    enqueue_alert,
    enqueue_for_notification,
    process_pending,
    run_briefings,
    scan_market_movements,
)
from app.services.notifications import NotificationService

TEST_SECRET = "telegram-unit-test-secret-do-not-use-in-production-0123456789"


def tg_settings(**overrides) -> Settings:
    values = {
        "registration_enabled": True,
        "auth_secret_key": TEST_SECRET,
        "api_key": "",
        "rate_limit_enabled": False,
        "telegram_bot_token": "123456:dummy-test-token-not-real-0000",
        "telegram_webhook_secret": "test-webhook-secret-value",
        "telegram_mode": "webhook",
    }
    values.update(overrides)
    return get_settings().model_copy(update=values)


@pytest.fixture()
def tg_client(db):
    settings = tg_settings()
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as client:
        # Authenticate as the bootstrap owner (registration-enabled settings
        # require real credentials instead of the anonymous-dev fallback).
        from app.core.password import hash_password

        owner = _owner(db)
        owner.password_hash = hash_password("Owner-Passphrase!2026", settings)
        db.commit()
        login = client.post(
            "/api/auth/login",
            json={"email": owner.email, "password": "Owner-Passphrase!2026"},
        )
        assert login.status_code == 200, login.text
        client.headers.update({"Authorization": f"Bearer {login.json()['access_token']}"})
        yield client, settings
    app.dependency_overrides.clear()


class FakeTelegramClient:
    configured = True

    def __init__(self, *, fail_with: Exception | None = None):
        self.sent: list[tuple[str, str]] = []
        self.fail_with = fail_with
        self.webhook_calls: list[tuple[str, dict]] = []

    async def send_message(self, chat_id, text, *, parse_mode="HTML"):
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append((str(chat_id), text))
        return {"message_id": len(self.sent)}

    async def get_updates(self, offset=None, timeout=0):
        return []

    async def set_webhook(self, url, *, secret_token=None):
        self.webhook_calls.append(("set", {"url": url, "secret_token": secret_token}))
        return True

    async def delete_webhook(self):
        self.webhook_calls.append(("delete", {}))
        return True

    async def get_webhook_info(self):
        return {"url": "https://example.invalid/api/telegram/webhook", "pending_update_count": 0}

    async def get_me(self):
        if self.fail_with is not None:
            raise self.fail_with
        return {"username": "marketpulse_test_bot"}


def _update(chat_id: int, text: str, *, update_id: int = 1, username: str | None = "tester") -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": chat_id + 5000, "username": username},
            "text": text,
            "date": int(datetime.now(timezone.utc).timestamp()),
        },
    }


def _owner(db) -> User:
    user = db.get(User, BOOTSTRAP_OWNER_ID) or db.scalar(select(User).limit(1))
    if user is None:
        user = User(id=BOOTSTRAP_OWNER_ID, email="owner@marketpulse.local", password_hash="x", role="OWNER")
        db.add(user)
        db.commit()
    return user


def _link_chat(db, settings, *, chat_id=99001, username="tester"):
    owner = _owner(db)
    code, _expires = create_link_code(db, owner.id, settings)
    db.commit()
    fake = FakeTelegramClient()
    asyncio.run(handle_update(db, settings, fake, _update(chat_id, f"/link {code}", username=username)))
    db.commit()
    return owner, fake


def _register_second_user(client, email="second@example.com"):
    resp = client.post("/api/auth/register", json={"email": email, "display_name": "Second", "password": "Str0ng-Passphrase!2026"})
    assert resp.status_code == 201, resp.text
    login = client.post("/api/auth/login", json={"email": email, "password": "Str0ng-Passphrase!2026"})
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------------------- #
# Configuration / client behaviour
# --------------------------------------------------------------------------- #


def test_missing_token_client_is_unavailable():
    settings = get_settings().model_copy(update={"telegram_bot_token": ""})
    client = HttpxTelegramClient(settings)
    assert client.configured is False
    with pytest.raises(TelegramUnavailable):
        asyncio.run(client.send_message("1", "hello"))


def test_scheduler_jobs_skip_without_token():
    from app.workers.scheduler import telegram_dispatch_job, telegram_poll_job

    settings = get_settings().model_copy(update={"telegram_bot_token": "", "telegram_mode": "polling"})
    assert asyncio.run(telegram_dispatch_job(settings))["skipped"] is True
    assert asyncio.run(telegram_poll_job(settings))["skipped"] is True

    webhook_settings = tg_settings()
    assert asyncio.run(telegram_poll_job(webhook_settings))["skipped"] is True


def test_message_formatting_escapes_and_splits():
    from app.services.telegram import esc

    text = format_message("Alert <b>now</b>", [(None, esc("A & B <script>"))])
    assert "&lt;b&gt;now&lt;/b&gt;" in text
    assert "&lt;script&gt;" in text
    long_body = "\n".join(f"line {i} " + "x" * 50 for i in range(200))
    chunks = split_message(long_body, limit=4096)
    assert len(chunks) > 1
    assert all(len(chunk) <= 4096 for chunk in chunks)


# --------------------------------------------------------------------------- #
# Linking lifecycle + isolation
# --------------------------------------------------------------------------- #


def test_link_code_flow_single_use_and_expiry(seeded_db):
    db = seeded_db
    settings = tg_settings()
    owner = _owner(db)
    code, expires = create_link_code(db, owner.id, settings)
    db.commit()
    stored = db.scalars(select(TelegramLinkCode)).all()
    assert len(stored) == 1
    assert stored[0].code_hash != code  # plaintext is never stored
    assert len(code) >= 8

    link = redeem_link_code(db, settings, chat_id="555", telegram_user_id="42", username="me", code=code)
    db.commit()
    assert link.status == "linked"
    assert stored[0].used_at is not None

    with pytest.raises(TelegramLinkError):
        redeem_link_code(db, settings, chat_id="556", telegram_user_id="43", username="x", code=code)
    db.rollback()

    code2, _ = create_link_code(db, owner.id, settings)
    row2 = db.scalar(select(TelegramLinkCode).where(TelegramLinkCode.used_at.is_(None)))
    row2.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    with pytest.raises(TelegramLinkError):
        redeem_link_code(db, settings, chat_id="557", telegram_user_id="44", username="y", code=code2)
    db.rollback()


def test_same_chat_can_link_multiple_accounts_on_common_bot(seeded_db):
    # One common bot for all accounts: a chat is never "stolen" - linking it
    # to a second account creates that account's own link row (still gated
    # by a fresh single-use code issued to that account).
    db = seeded_db
    settings = tg_settings()
    owner, _fake = _link_chat(db, settings, chat_id=777001)
    other = User(email="other@example.com", password_hash="x", role="VIEWER")
    db.add(other)
    db.commit()
    code, _ = create_link_code(db, other.id, settings)
    db.commit()
    link = redeem_link_code(db, settings, chat_id="777001", telegram_user_id="9", username="z", code=code)
    db.commit()
    assert link.user_id == other.id
    assert get_link_for_user(db, owner.id) is not None
    assert get_link_for_user(db, other.id) is not None


def test_start_deep_link_code_connects_account(seeded_db):
    db = seeded_db
    settings = tg_settings()
    owner = _owner(db)
    code, _ = create_link_code(db, owner.id, settings)
    db.commit()
    fake = FakeTelegramClient()
    asyncio.run(handle_update(db, settings, fake, _update(88001, f"/start {code}")))
    db.commit()
    assert get_link_for_user(db, owner.id) is not None
    assert any("Linked" in text for _chat, text in fake.sent)


def test_status_and_link_code_api_never_expose_secrets(seeded_db, tg_client):
    client, settings = tg_client
    owner = _owner(seeded_db)
    seeded_db.commit()

    status = client.get("/api/telegram/status")
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["configured"] is True
    assert body["linked"] is False  # fresh seeded DB per test? link codes below must not link
    assert "chat_id" not in status.text
    assert settings.telegram_bot_token not in status.text

    created = client.post("/api/telegram/link-code")
    assert created.status_code == 200, created.text
    code = created.json()["code"]
    # The DB holds only the hash.
    rows = seeded_db.scalars(select(TelegramLinkCode)).all()
    assert all(row.code_hash != code for row in rows)

    fake = FakeTelegramClient()
    asyncio.run(handle_update(seeded_db, settings, fake, _update(88001, f"/link {code}", username="ownerchat")))
    seeded_db.commit()

    status2 = client.get("/api/telegram/status").json()
    assert status2["linked"] is True
    assert status2["username"] == "ownerchat"
    assert "88001" not in client.get("/api/telegram/status").text

    # A second user sees their own unlinked status (isolation).
    headers = _register_second_user(client)
    other_status = client.get("/api/telegram/status", headers=headers)
    assert other_status.status_code == 200, other_status.text
    assert other_status.json()["linked"] is False


def test_unlink_stops_delivery(seeded_db, tg_client):
    client, settings = tg_client
    owner, fake = _link_chat(seeded_db, settings, chat_id=88002)
    seeded_db.commit()
    resp = client.delete("/api/telegram/link")
    assert resp.status_code == 200 and resp.json()["unlinked"] is True
    seeded_db.commit()
    assert get_link_for_user(seeded_db, owner.id) is None
    # Commands from the now-unlinked chat are gated again.
    fake2 = FakeTelegramClient()
    asyncio.run(handle_update(seeded_db, settings, fake2, _update(88002, "/news")))
    assert "not linked" in fake2.sent[0][1].lower()


def test_unauthorized_commands_require_link(seeded_db):
    db = seeded_db
    settings = tg_settings()
    fake = FakeTelegramClient()
    for command in ("/news", "/watchlist", "/predictions", "/health", "/digest", "/analyze AAPL", "/alerts"):
        fake.sent.clear()
        asyncio.run(handle_update(db, settings, fake, _update(123456, command)))
        joined = " ".join(text for _chat, text in fake.sent)
        assert "not linked" in joined.lower(), command


# --------------------------------------------------------------------------- #
# Commands against stored data
# --------------------------------------------------------------------------- #


def test_commands_use_real_stored_data(seeded_db, make_event, make_prediction):
    db = seeded_db
    settings = tg_settings()
    owner, _link_fake = _link_chat(db, settings, chat_id=99002)
    event = make_event(headline="Apple earnings beat expectations xyz")
    make_prediction(event, horizon=3)
    db.commit()

    fake = FakeTelegramClient()
    asyncio.run(handle_update(db, settings, fake, _update(99002, "/news", update_id=10)))
    assert "Apple earnings beat expectations xyz" in fake.sent[-1][1]

    fake.sent.clear()
    asyncio.run(handle_update(db, settings, fake, _update(99002, "/predictions", update_id=11)))
    predictions_text = fake.sent[-1][1]
    assert "AAPL" in predictions_text
    assert "uncalibrated" in predictions_text

    fake.sent.clear()
    asyncio.run(handle_update(db, settings, fake, _update(99002, "/analyze AAPL", update_id=12)))
    analyze_text = fake.sent[-1][1]
    assert "Observed facts" in analyze_text
    assert "Model predictions" in analyze_text

    fake.sent.clear()
    asyncio.run(handle_update(db, settings, fake, _update(99002, "/overview", update_id=13)))
    assert "Stored activity" in fake.sent[-1][1]

    fake.sent.clear()
    asyncio.run(handle_update(db, settings, fake, _update(99002, "/analyze NOSUCHSYMBOL", update_id=14)))
    assert "No instrument matching" in fake.sent[-1][1]

    fake.sent.clear()
    asyncio.run(handle_update(db, settings, fake, _update(99002, "/digest", update_id=15)))
    assert "Apple earnings beat" in fake.sent[-1][1]


def test_watchlist_command_scoped_to_linked_user(seeded_db, add_price_bars):
    db = seeded_db
    settings = tg_settings()
    owner, _fake = _link_chat(db, settings, chat_id=99003)
    aapl = db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    watchlist = Watchlist(user_id=owner.id, name="Main")
    db.add(watchlist)
    db.flush()
    db.add(WatchlistItem(watchlist_id=watchlist.id, instrument_id=aapl.id))
    db.commit()
    add_price_bars("AAPL", [(date(2024, 6, 3), 100.0), (date(2024, 6, 4), 110.0)])

    fake = FakeTelegramClient()
    asyncio.run(handle_update(db, settings, fake, _update(99003, "/watchlist", update_id=20)))
    text = fake.sent[-1][1]
    assert "AAPL" in text
    assert "+10.00%" in text


# --------------------------------------------------------------------------- #
# Preferences, pause, dedup, cooldown, quiet hours, priority routing
# --------------------------------------------------------------------------- #


def test_pause_resume_and_preference_suppression(seeded_db, tg_client):
    client, settings = tg_client
    owner, _fake = _link_chat(seeded_db, settings, chat_id=99004)
    seeded_db.commit()

    fake = FakeTelegramClient()
    asyncio.run(handle_update(seeded_db, settings, fake, _update(99004, "/pause", update_id=30)))
    seeded_db.commit()
    assert get_preferences(seeded_db, owner.id).paused is True

    paused_row = enqueue_alert(
        seeded_db, settings, user_id=owner.id, category="news", priority="HIGH",
        dedup_key="pause-test-1", title="t", body="b",
    )
    assert paused_row.status == "suppressed"
    assert paused_row.meta["suppressed_reason"] == "paused"

    asyncio.run(handle_update(seeded_db, settings, fake, _update(99004, "/resume", update_id=31)))
    seeded_db.commit()
    assert get_preferences(seeded_db, owner.id).paused is False

    resp = client.put("/api/telegram/preferences", json={"minimum_priority": "CRITICAL", "categories": {"news": False}})
    assert resp.status_code == 200, resp.text
    seeded_db.commit()

    below = enqueue_alert(
        seeded_db, settings, user_id=owner.id, category="market", priority="NORMAL",
        dedup_key="prio-test-1", title="t", body="b",
    )
    assert below.status == "suppressed"
    assert below.meta["suppressed_reason"] == "below_minimum_priority"

    disabled_cat = enqueue_alert(
        seeded_db, settings, user_id=owner.id, category="news", priority="CRITICAL",
        dedup_key="prio-test-2", title="t", body="b",
    )
    assert disabled_cat.status == "suppressed"
    assert disabled_cat.meta["suppressed_reason"] == "category_disabled"

    critical = enqueue_alert(
        seeded_db, settings, user_id=owner.id, category="market", priority="CRITICAL",
        dedup_key="prio-test-3", title="t", body="b", immediate=True,
    )
    assert critical.status == "pending"
    seeded_db.commit()


def test_dedup_cooldown_and_quiet_hours(seeded_db):
    db = seeded_db
    settings = tg_settings(telegram_normal_batch_delay_minutes=0)
    owner, _fake = _link_chat(db, settings, chat_id=99005)
    db.commit()
    instrument_id = db.scalar(select(Instrument.id).where(Instrument.ticker == "AAPL"))

    first = enqueue_alert(
        db, settings, user_id=owner.id, category="market", priority="HIGH",
        dedup_key="dedup-1", title="t", body="b", meta={"instrument_id": instrument_id},
    )
    db.commit()
    again = enqueue_alert(
        db, settings, user_id=owner.id, category="market", priority="HIGH",
        dedup_key="dedup-1", title="t2", body="b2", meta={"instrument_id": instrument_id},
    )
    assert again.id == first.id
    assert db.scalar(select(func.count()).select_from(TelegramDelivery).where(TelegramDelivery.dedup_key == "dedup-1")) == 1

    cooled = enqueue_alert(
        db, settings, user_id=owner.id, category="market", priority="HIGH",
        dedup_key="dedup-2", title="t", body="b", meta={"instrument_id": instrument_id},
    )
    assert cooled.status == "suppressed"
    assert cooled.meta["suppressed_reason"] == "cooldown"
    db.commit()

    prefs = get_preferences(db, owner.id)
    prefs.quiet_hours_start = "00:00"
    prefs.quiet_hours_end = "23:59"
    prefs.timezone = "UTC"
    prefs.cooldown_minutes = 0
    db.commit()
    quiet = enqueue_alert(
        db, settings, user_id=owner.id, category="market", priority="HIGH",
        dedup_key="quiet-1", title="t", body="b", meta={"instrument_id": "other-instrument"},
    )
    assert quiet.status == "pending"
    assert quiet.meta.get("delayed_quiet_hours") is True
    assert quiet.scheduled_for > datetime.now(timezone.utc)

    critical = enqueue_alert(
        db, settings, user_id=owner.id, category="market", priority="CRITICAL",
        dedup_key="quiet-2", title="t", body="b", meta={"instrument_id": "other-2"},
    )
    assert critical.status == "pending"
    assert not critical.meta.get("delayed_quiet_hours")
    db.commit()


# --------------------------------------------------------------------------- #
# Dispatch: success, rate-limit back-off, failure exhaustion, history API
# --------------------------------------------------------------------------- #


def test_process_pending_sends_and_records_history(seeded_db, tg_client):
    client, settings = tg_client
    owner, _fake = _link_chat(seeded_db, settings, chat_id=99006)
    seeded_db.commit()
    row = enqueue_alert(
        seeded_db, settings, user_id=owner.id, category="system", priority="CRITICAL",
        dedup_key="send-1", title="Hello <b>world</b>", body="Body & facts",
    )
    seeded_db.commit()
    fake = FakeTelegramClient()
    result = asyncio.run(process_pending(seeded_db, settings, fake, user_id=owner.id))
    assert result["sent"] == 1
    seeded_db.expire_all()
    refreshed = seeded_db.get(TelegramDelivery, row.id)
    assert refreshed.status == "sent"
    assert refreshed.sent_at is not None
    assert refreshed.provider_message_id is not None
    assert "&lt;b&gt;world&lt;/b&gt;" in fake.sent[0][1]  # title escaped in HTML mode

    history = client.get("/api/telegram/deliveries?status=sent")
    assert history.status_code == 200, history.text
    assert any(item["id"] == row.id for item in history.json())


def test_process_pending_rate_limit_and_exhaustion(seeded_db):
    db = seeded_db
    settings = tg_settings(telegram_max_send_attempts=2, telegram_normal_batch_delay_minutes=0)
    owner, _fake = _link_chat(db, settings, chat_id=99007)
    db.commit()
    row = enqueue_alert(
        db, settings, user_id=owner.id, category="system", priority="CRITICAL",
        dedup_key="rl-1", title="t", body="b",
    )
    db.commit()

    limited = FakeTelegramClient(fail_with=TelegramRateLimited("slow down", retry_after=120))
    result = asyncio.run(process_pending(db, settings, limited, user_id=owner.id))
    assert result["deferred"] == 1
    db.expire_all()
    refreshed = db.get(TelegramDelivery, row.id)
    assert refreshed.status == "pending"
    assert refreshed.attempts == 1
    assert refreshed.scheduled_for.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)
    assert "slow down" in (refreshed.last_error or "")

    refreshed.scheduled_for = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    failing = FakeTelegramClient(fail_with=TelegramError("chat not found"))
    result2 = asyncio.run(process_pending(db, settings, failing, user_id=owner.id))
    assert result2["failed"] == 1  # second attempt exhausts max=2
    db.expire_all()
    assert db.get(TelegramDelivery, row.id).status == "failed"


def test_notification_bridge_enqueues_once(seeded_db):
    db = seeded_db
    settings = tg_settings(telegram_normal_batch_delay_minutes=0)
    owner, _fake = _link_chat(db, settings, chat_id=99008)
    db.commit()
    notification = Notification(
        user_id=owner.id, title="[{HIGH}] Headline", body="body facts", priority="HIGH",
        channel="dashboard", status="sent", dedup_key=f"{owner.id}:event:bridge-1",
        meta={"trigger": "event", "instrument_id": "inst-1"},
    )
    db.add(notification)
    db.commit()
    first = enqueue_for_notification(db, settings, notification)
    db.commit()
    second = enqueue_for_notification(db, settings, notification)
    assert first is not None and second is not None
    assert first.id == second.id
    assert first.category == "news"
    assert first.priority == "HIGH"


# --------------------------------------------------------------------------- #
# Market scan + briefings
# --------------------------------------------------------------------------- #


def test_market_scan_alerts_once_per_day(seeded_db, add_price_bars):
    db = seeded_db
    settings = tg_settings(telegram_normal_batch_delay_minutes=0)
    owner, _fake = _link_chat(db, settings, chat_id=99009)
    db.commit()
    aapl = db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    watchlist = Watchlist(user_id=owner.id, name="Main")
    db.add(watchlist)
    db.flush()
    db.add(WatchlistItem(watchlist_id=watchlist.id, instrument_id=aapl.id))
    db.commit()
    prefs = get_preferences(db, owner.id)
    prefs.min_price_move_pct = 5.0
    prefs.cooldown_minutes = 0
    db.commit()
    add_price_bars("AAPL", [(date(2024, 6, 3), 100.0), (date(2024, 6, 4), 112.0)])

    first = scan_market_movements(db, settings)
    assert first["created"] >= 1
    second = scan_market_movements(db, settings)
    assert second["created"] == 0  # dedup key already exists

    rows = db.scalars(select(TelegramDelivery).where(TelegramDelivery.category == "market")).all()
    assert rows
    assert "+12.00%" in rows[0].body
    assert rows[0].meta["instrument_id"] == aapl.id


def test_briefings_only_when_data_exists(seeded_db, make_event):
    db = seeded_db
    settings = tg_settings(telegram_digest_time="00:00")
    owner, _fake = _link_chat(db, settings, chat_id=99010)
    db.commit()
    assert run_briefings(db, settings)["queued"] == 0
    make_event(headline="Briefing-worthy stored event xyz")
    db.commit()
    from app.services.telegram_dispatch import build_digest

    result = run_briefings(db, settings)
    assert result["queued"] >= 1
    rows = db.scalars(select(TelegramDelivery).where(TelegramDelivery.category == "briefings")).all()
    assert rows and "Briefing-worthy" in rows[0].body
    # LOW-priority briefings are digest-scheduled even though the default
    # minimum priority is NORMAL (the floor must not suppress digests).
    assert rows[0].status == "pending"
    assert rows[0].meta.get("batched_digest") is True


# --------------------------------------------------------------------------- #
# Webhook validation, replay protection, test endpoint
# --------------------------------------------------------------------------- #


def test_webhook_secret_replay_and_stale_guards(seeded_db, tg_client, monkeypatch):
    client, settings = tg_client
    fake = FakeTelegramClient()
    monkeypatch.setattr("app.api.routes.telegram.get_telegram_client", lambda s: fake)
    update = _update(555000, "/start", update_id=424242)

    no_secret = client.post("/api/telegram/webhook", json=update)
    assert no_secret.status_code == 401

    wrong = client.post("/api/telegram/webhook", json=update, headers={"X-Telegram-Bot-Api-Secret-Token": "nope"})
    assert wrong.status_code == 401

    headers = {"X-Telegram-Bot-Api-Secret-Token": settings.telegram_webhook_secret}
    ok = client.post("/api/telegram/webhook", json=update, headers=headers)
    assert ok.status_code == 200, ok.text
    assert fake.sent and "verification code" in fake.sent[-1][1].lower()

    sends_before = len(fake.sent)
    replay = client.post("/api/telegram/webhook", json=update, headers=headers)
    assert replay.json().get("duplicate") is True
    assert len(fake.sent) == sends_before

    stale = _update(555000, "/start", update_id=424243)
    stale["message"]["date"] = int(datetime.now(timezone.utc).timestamp()) - 3600
    stale_resp = client.post("/api/telegram/webhook", json=stale, headers=headers)
    assert stale_resp.json().get("stale") is True


def test_test_endpoint_requires_link_then_sends(seeded_db, tg_client, monkeypatch):
    client, settings = tg_client
    owner = _owner(seeded_db)
    seeded_db.commit()
    fake = FakeTelegramClient()
    monkeypatch.setattr("app.api.routes.telegram.get_bot_client_for_user", lambda db, s, uid: fake)

    unlinked = client.post("/api/telegram/test", json={})
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json()["queued"] is False

    _link_chat(seeded_db, settings, chat_id=99011)
    seeded_db.commit()
    sent = client.post("/api/telegram/test", json={})
    assert sent.status_code == 200, sent.text
    assert sent.json()["queued"] is True
    assert fake.sent


def test_webhook_set_requires_https(seeded_db, tg_client, monkeypatch):
    client, settings = tg_client
    fake = FakeTelegramClient()
    monkeypatch.setattr("app.api.routes.telegram.get_telegram_client", lambda s: fake)
    bad = client.post("/api/telegram/webhook/set", json={"url": "http://example.com/hook"})
    assert bad.status_code == 422
    good = client.post("/api/telegram/webhook/set", json={"url": "https://example.com/api/telegram/webhook"})
    assert good.status_code == 200, good.text
    assert fake.webhook_calls[0][0] == "set"
    assert fake.webhook_calls[0][1]["secret_token"] == settings.telegram_webhook_secret


def test_notification_service_bridge_does_not_break_store(seeded_db):
    """Telegram enqueue hooks must never break the existing notification path."""
    db = seeded_db
    settings = tg_settings(telegram_normal_batch_delay_minutes=0)
    owner, _fake = _link_chat(db, settings, chat_id=99012)
    db.commit()
    from app.models.user import UserSettings
    from app.schemas.user import NotificationThresholds

    thresholds_row = db.scalar(
        select(UserSettings).where(UserSettings.user_id == owner.id, UserSettings.key == "notifications")
    )
    values = NotificationThresholds(notify_on_data_quality_warnings=True, min_priority="LOW").model_dump()
    if thresholds_row is None:
        db.add(UserSettings(user_id=owner.id, key="notifications", value=values))
    else:
        thresholds_row.value = values
    db.commit()
    service = NotificationService(db, settings)
    created = service.on_data_quality_warning("inst-x", "TEST_CODE", "REJECT", "csv-import")
    db.commit()
    assert created  # in-app notification still created
    deliveries = db.scalars(select(TelegramDelivery).where(TelegramDelivery.user_id == owner.id)).all()
    assert deliveries
    assert deliveries[0].category == "health"


def test_setup_status_configured_reports_everything_without_secrets(seeded_db, tg_client, monkeypatch):
    client, settings = tg_client
    fake = FakeTelegramClient()
    monkeypatch.setattr("app.api.routes.telegram.get_telegram_client", lambda s: fake)

    resp = client.get("/api/telegram/setup-status")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["configured"] is True
    assert body["mode"] == "webhook"
    assert body["telegram_api"]["reachable"] is True
    assert body["telegram_api"]["bot_username"] == "marketpulse_test_bot"
    assert body["webhook"]["configured"] is True
    assert body["webhook"]["url_host"] == "example.invalid"
    assert body["database"]
    assert "telegram_dispatch" in {job["name"] for job in body["worker"]["telegram_jobs"]}
    assert body["dispatcher"]["available"] is True
    # Secrets and chat ids never leave the backend.
    assert settings.telegram_bot_token not in resp.text
    assert settings.telegram_webhook_secret not in resp.text


def test_setup_status_unconfigured_and_unreachable_are_safe(seeded_db, tg_client, monkeypatch):
    client, settings = tg_client
    # Unconfigured: no token -> reported, not an error.
    app.dependency_overrides[get_settings] = lambda: tg_settings(telegram_bot_token="")
    resp = client.get("/api/telegram/setup-status")
    assert resp.status_code == 200, resp.text
    assert resp.json()["configured"] is False
    assert resp.json()["telegram_api"]["reachable"] is False

    # Configured but Telegram unreachable: sanitized detail, token scrubbed.
    app.dependency_overrides[get_settings] = lambda: settings
    leaky = FakeTelegramClient(fail_with=TelegramError(f"bad request with token {settings.telegram_bot_token}"))

    async def _fail_info():
        raise TelegramError(f"webhook lookup failed {settings.telegram_bot_token}")

    leaky.get_webhook_info = _fail_info  # type: ignore[method-assign]
    monkeypatch.setattr("app.api.routes.telegram.get_telegram_client", lambda s: leaky)
    resp2 = client.get("/api/telegram/setup-status")
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["telegram_api"]["reachable"] is False
    assert settings.telegram_bot_token not in resp2.text
    assert resp2.json()["webhook"]["configured"] is False


def test_scheduler_job_dispatch_sends(seeded_db, monkeypatch):
    from app.workers.scheduler import telegram_dispatch_job

    db = seeded_db
    settings = tg_settings(telegram_normal_batch_delay_minutes=0)
    owner, _fake = _link_chat(db, settings, chat_id=99013)
    db.commit()
    enqueue_alert(
        db, settings, user_id=owner.id, category="system", priority="CRITICAL",
        dedup_key="job-1", title="t", body="b",
    )
    db.commit()
    fake = FakeTelegramClient()
    monkeypatch.setattr("app.workers.scheduler.get_settings", lambda: settings, raising=False)
    # Scheduler dispatch resolves a per-account client via a factory;
    # patch the resolver it imports lazily inside the job.
    import app.services.telegram as telegram_service

    monkeypatch.setattr(telegram_service, "get_bot_client_for_user", lambda db, s, uid: fake)
    result = asyncio.run(telegram_dispatch_job(settings))
    assert result.get("sent") == 1
    assert fake.sent
