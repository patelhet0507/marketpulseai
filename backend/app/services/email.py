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
