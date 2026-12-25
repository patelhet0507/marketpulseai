"""SMTP email delivery (stdlib smtplib; no extra dependencies).

Used for account recovery emails (password reset tokens). When SMTP is not
configured, emails are skipped and callers fall back to out-of-band delivery
(e.g. the reset token is returned in the API response).
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from app.core.config import Settings

logger = logging.getLogger(__name__)


def send_email(settings: Settings, *, to: str, subject: str, text: str) -> bool:
    """Send a plain-text email via SMTP.

    Returns False (and logs) when SMTP is not configured or the send fails,
    so callers can degrade gracefully.
    """
    if not (settings.smtp_host and settings.smtp_user and settings.smtp_password and settings.smtp_from):
        logger.info("SMTP is not configured; skipping email to %s", to)
        return False
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=settings.db_connect_timeout) as smtp:
            if settings.smtp_use_tls:
                smtp.starttls()
            smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(message)
        return True
    except Exception as exc:
        logger.error("SMTP send failed for %s: %s", to, exc)
        return False


def send_password_reset_email(settings: Settings, *, to: str, token: str) -> bool:
    """Send the one-time password reset token to the account owner."""
    subject = "MarketPulse AI password reset"
    lines = [
        "A password reset was requested for your MarketPulse AI account.",
        "Use the one-time reset token below to set a new password:",
        "",
        token,
        "",
    ]
    if settings.frontend_url:
        lines += [
            f"Or open this link: {settings.frontend_url.rstrip('/')}/reset-password?token={token}",
            "",
        ]
    lines.append("The token expires in 30 minutes and can only be used once.")
    lines.append("If you did not request this, ignore this email; your password is unchanged.")
    return send_email(settings, to=to, subject=subject, text="\n".join(lines))


def send_group_invite_email(settings: Settings, *, to: str, invite_link: str, expires_minutes: int = 10) -> bool:
    """Email a one-time Telegram group invitation to the account's email.

    The link is single-use and join-request based: possession alone admits
    nobody - the bot approves only the verified Telegram numeric ID that
    this invitation was issued for.
    """
    subject = "Your MarketPulseAI Telegram Group Invitation"
    lines = [
        "Your Telegram identity verification succeeded.",
        "",
        "Use this one-time private group invitation link within "
        f"{expires_minutes} minutes, opened with the verified Telegram account you just connected:",
        invite_link,
        "",
        "Do not forward this link. It only works for your verified Telegram identity, "
        "expires quickly, and is revoked after use or when a fresh invitation is requested.",
    ]
    return send_email(settings, to=to, subject=subject, text="\n".join(lines))


# ---------------------------------------------------------------------------
# Per-user email notification preferences (stored in user_settings)
# ---------------------------------------------------------------------------

EMAIL_NOTIFICATION_EVENTS: tuple[str, ...] = (
    "login",
    "registration",
    "api_key_created",
    "api_key_rotated",
    "api_key_revoked",
    "password_changed",
    "password_reset_requested",
    "password_reset_completed",
)

EMAIL_NOTIFICATIONS_KEY = "email_notifications"


def smtp_configured(settings: Settings) -> bool:
    return bool(settings.smtp_host and settings.smtp_user and settings.smtp_password and settings.smtp_from)


def get_email_notification_settings(db, user_id: str) -> dict:
    """Merged preferences: stored values over all-enabled defaults."""
    from sqlalchemy import select

    from app.models.user import UserSettings

    events = {event: True for event in EMAIL_NOTIFICATION_EVENTS}
    notifier_emails: list[str] = []
    row = db.scalar(
        select(UserSettings).where(
            UserSettings.user_id == user_id, UserSettings.key == EMAIL_NOTIFICATIONS_KEY
        )
    )
    if row is not None and isinstance(row.value, dict):
        stored_events = row.value.get("events") or {}
        for event in EMAIL_NOTIFICATION_EVENTS:
            if event in stored_events:
                events[event] = bool(stored_events[event])
        notifier_emails = [str(e).strip().lower() for e in (row.value.get("notifier_emails") or []) if str(e).strip()]
    return {"events": events, "notifier_emails": notifier_emails}


def set_email_notification_settings(db, user_id: str, *, events: dict | None, notifier_emails: list | None) -> dict:
    """Merge partial event toggles and/or replace the notifier email list."""
    from sqlalchemy import select

    from app.models.user import UserSettings

    current = get_email_notification_settings(db, user_id)
    if events:
        for event, enabled in events.items():
            if event in current["events"]:
                current["events"][event] = bool(enabled)
    if notifier_emails is not None:
        seen: set[str] = set()
        cleaned: list[str] = []
        for email in notifier_emails:
            normalized = str(email).strip().lower()
            if normalized and normalized not in seen:
                seen.add(normalized)
                cleaned.append(normalized)
        current["notifier_emails"] = cleaned
    row = db.scalar(
        select(UserSettings).where(
            UserSettings.user_id == user_id, UserSettings.key == EMAIL_NOTIFICATIONS_KEY
        )
    )
    if row is None:
        db.add(UserSettings(user_id=user_id, key=EMAIL_NOTIFICATIONS_KEY, value=current))
    else:
        row.value = current
    db.flush()
    return current


def queue_email_notification(
    background_tasks,
    db,
    settings: Settings,
    user,
    event: str,
    subject: str,
    text: str,
    *,
    include_user: bool = True,
) -> None:
    """Queue an activity email to the user and their extra notifier addresses.

    Skipped entirely when the event is toggled off for the user or SMTP is
    not configured. Recipient strings are snapshotted now; no DB access is
    needed by the background task.
    """
    if event not in EMAIL_NOTIFICATION_EVENTS or not smtp_configured(settings):
        return
    prefs = get_email_notification_settings(db, user.id)
    if not prefs["events"].get(event, True):
        return
    recipients: list[str] = []
    if include_user and user.email:
        recipients.append(user.email)
    recipients.extend(prefs["notifier_emails"])
    seen: set[str] = set()
    for recipient in recipients:
        normalized = recipient.strip().lower()
        if normalized and normalized not in seen:
            seen.add(normalized)
            background_tasks.add_task(send_email, settings, to=normalized, subject=subject, text=text)
