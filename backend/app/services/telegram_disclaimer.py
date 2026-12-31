"""Daily SEBI disclaimer delivery to eligible Telegram subscribers.

Idempotency layers (restart / multi-instance safe):
1. The scheduler runs under the existing singleton DB lease, so only one
   instance executes at a time.
2. ``telegram_disclaimer_deliveries`` is UNIQUE(user_id, delivery_date,
   disclaimer_version) — the ensure phase creates at most one row per user
   per calendar day (in the recipient's timezone), however often the job,
   a restart, or a racing instance runs.
3. The send phase only touches ``pending`` rows and flips them to ``sent``
   in the same transaction; a row already ``sent`` is never resent.

Eligibility (re-checked at ensure time *and* at send time): account active,
Telegram DM link ``linked``, Telegram identity ``verified``, and Telegram
preferences enabled and not paused. Quiet hours / priority floors / category
filters deliberately do not apply — this is a compliance notice, but paused
or disabled subscriptions are still honoured. Rows left unsent past their
calendar day expire (``failed``/expired) instead of being delivered stale;
the recipient simply gets the next day's disclaimer.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import get_logger, log_event, sanitize_log_text
from app.db.base import utcnow
from app.models.telegram import TelegramDisclaimerDelivery, TelegramLink
from app.models.user import User
from app.services.disclaimer import DISCLAIMER_VERSION, TELEGRAM_DISCLAIMER_MESSAGE
from app.services.telegram import get_identity_for_user, get_preferences
from app.services.telegram_client import TelegramError, TelegramRateLimited

logger = get_logger(__name__)
DEFAULT_TIMEZONE = "Asia/Kolkata"


def _tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def _parse_hhmm(value: str | None) -> time:
    try:
        hours, minutes = str(value or "08:00").split(":")
        return time(int(hours), int(minutes))
    except (ValueError, AttributeError):
        return time(8, 0)


def _eligible_reason(db: Session, settings: Settings, link: TelegramLink) -> str | None:
    """Return a suppression reason, or None when the recipient is eligible."""
    user = db.get(User, link.user_id)
    if user is None or not user.is_active:
        return "inactive_account"
    if get_identity_for_user(db, link.user_id) is None:
        return "unverified_identity"
    prefs = get_preferences(db, link.user_id)
    if not prefs.enabled:
        return "disabled"
    if prefs.paused:
        return "paused"
    return None


def _recipient_tz(db: Session, settings: Settings, user_id: str) -> ZoneInfo:
    prefs = get_preferences(db, user_id)
    name = getattr(prefs, "timezone", None) or settings.telegram_disclaimer_timezone or DEFAULT_TIMEZONE
    return _tz(name)


def ensure_daily_rows(
    db: Session, settings: Settings, *, now: datetime | None = None
) -> dict:
    """Create today's pending row for every eligible, due recipient."""
    now = now or utcnow()
    counts = {"created": 0, "existing": 0, "skipped": 0, "not_due": 0}
    due_time = _parse_hhmm(settings.telegram_disclaimer_time)
    links = db.scalars(select(TelegramLink).where(TelegramLink.status == "linked")).all()
    for link in links:
        reason = _eligible_reason(db, settings, link)
        if reason is not None:
            counts["skipped"] += 1
            continue
        tz = _recipient_tz(db, settings, link.user_id)
        local_now = now.astimezone(tz)
        if local_now.time() < due_time:
            counts["not_due"] += 1
            continue
        today = local_now.date()
        existing = db.scalar(
            select(TelegramDisclaimerDelivery.id).where(
                TelegramDisclaimerDelivery.user_id == link.user_id,
                TelegramDisclaimerDelivery.delivery_date == today,
                TelegramDisclaimerDelivery.disclaimer_version == DISCLAIMER_VERSION,
            )
        )
        if existing is not None:
            counts["existing"] += 1
            continue
        identity = get_identity_for_user(db, link.user_id)
        row = TelegramDisclaimerDelivery(
            user_id=link.user_id,
            link_id=link.id,
            telegram_user_id=(identity.telegram_user_id if identity else link.telegram_user_id),
            chat_id=link.chat_id,
            delivery_date=today,
            timezone=str(tz),
            disclaimer_version=DISCLAIMER_VERSION,
            status="pending",
            attempts=0,
            scheduled_for=now,
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
            counts["created"] += 1
        except IntegrityError:
            db.rollback()
            counts["existing"] += 1
    db.commit()
    return counts


async def process_due_disclaimers(
    db: Session, settings: Settings, client, *, limit: int = 100, now: datetime | None = None
) -> dict:
    """Send due pending disclaimer rows; persist every attempt outcome."""
    now = now or utcnow()
    counts = {"sent": 0, "failed": 0, "deferred": 0, "suppressed": 0, "expired": 0}
    is_factory = callable(client) and not hasattr(client, "send_message")
    rows = db.scalars(
        select(TelegramDisclaimerDelivery)
        .where(
            TelegramDisclaimerDelivery.status == "pending",
            TelegramDisclaimerDelivery.scheduled_for <= now,
        )
        .order_by(TelegramDisclaimerDelivery.scheduled_for.asc())
        .limit(limit)
    ).all()
    max_attempts = max(1, int(settings.telegram_max_send_attempts))
    for row in rows:
        # Re-validate eligibility + calendar day at send time.
        link = db.get(TelegramLink, row.link_id) if row.link_id else None
        if link is None or link.status != "linked":
            row.status = "suppressed"
            row.last_error = "unlinked"
            counts["suppressed"] += 1
            db.flush()
            continue
        reason = _eligible_reason(db, settings, link)
        if reason is not None:
            row.status = "suppressed"
            row.last_error = reason
            counts["suppressed"] += 1
            db.flush()
            continue
        tz = _tz(row.timezone or str(_recipient_tz(db, settings, row.user_id)))
        today = now.astimezone(tz).date()
        if row.delivery_date < today:
            row.status = "failed"
            row.last_error = "expired: delivery date passed before successful send"
            counts["expired"] += 1
            db.flush()
            continue
        if row.delivery_date > today:
            counts["deferred"] += 1
            db.flush()
            continue
        user_client = client(row.user_id) if is_factory else client
        try:
            sent = await user_client.send_message(
                row.chat_id, TELEGRAM_DISCLAIMER_MESSAGE, parse_mode="Markdown"
            )
            row.status = "sent"
            row.sent_at = utcnow()
            row.last_attempt_at = row.sent_at
            row.attempts += 1
            row.last_error = None
            row.provider_message_id = (str(sent.get("message_id") or "") or None) if isinstance(sent, dict) else None
            counts["sent"] += 1
        except TelegramRateLimited as exc:
            row.attempts += 1
            row.last_attempt_at = utcnow()
            row.last_error = str(sanitize_log_text(exc))[:500]
            if row.attempts >= max_attempts:
                row.status = "failed"
                counts["failed"] += 1
            else:
                delay = min(max(float(exc.retry_after or 60.0), 5.0), 600.0)
                row.scheduled_for = utcnow() + timedelta(seconds=delay)
                counts["deferred"] += 1
        except TelegramError as exc:
            row.attempts += 1
            row.last_attempt_at = utcnow()
            row.last_error = str(sanitize_log_text(exc))[:500]
            lowered = row.last_error.lower()
            blocked = "blocked" in lowered or "403" in lowered
            if blocked or row.attempts >= max_attempts:
                row.status = "failed"
                counts["failed"] += 1
            else:
                row.scheduled_for = utcnow() + timedelta(minutes=2 ** row.attempts)
                counts["deferred"] += 1
        except Exception as exc:  # one bad recipient/bot must not stall the batch
            row.attempts += 1
            row.last_attempt_at = utcnow()
            row.last_error = str(sanitize_log_text(f"{type(exc).__name__}: {exc}"))[:500]
            if row.attempts >= max_attempts:
                row.status = "failed"
                counts["failed"] += 1
            else:
                row.scheduled_for = utcnow() + timedelta(minutes=2 ** row.attempts)
                counts["deferred"] += 1
        db.flush()
    db.commit()
    return counts


async def run_daily_disclaimer(
    db: Session, settings: Settings, client=None, *, now: datetime | None = None
) -> dict:
    """Ensure today's rows, then send everything due. Scheduler entry point."""
    ensured = ensure_daily_rows(db, settings, now=now)
    if client is None:
        from app.services.telegram import get_bot_client_for_user

        def client(user_id: str):  # per-account bot resolution (personal or platform)
            return get_bot_client_for_user(db, settings, user_id)

    sent = await process_due_disclaimers(db, settings, client, now=now)
    result = {**ensured, **sent}
    log_event(
        logger, logging.INFO, "Daily SEBI disclaimer run finished", component="telegram_disclaimer",
        status="success", created=result["created"], sent=result["sent"],
        failed=result["failed"], deferred=result["deferred"],
        suppressed=result["suppressed"], expired=result["expired"],
        skipped=result["skipped"], not_due=result["not_due"],
    )
    return result
