"""Telegram account linking, preferences and message formatting.

Ownership rule: a chat is bound to an account only by redeeming a
short-lived, single-use code that was issued to an authenticated dashboard
session. Codes are stored hashed (token pepper), expire in 10 minutes, and
are invalidated when a new code is issued for the same user. A username is
display metadata only - it never authenticates anyone.

Chat ids are stored server-side only; nothing in this module returns them to
the frontend.
"""

from __future__ import annotations

import hashlib
import hmac as hmac_lib
import html
import secrets
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import constant_time_equal, hash_token
from app.db.base import utcnow
from app.models.telegram import (
    TelegramBotConfig,
    TelegramIdentity,
    TelegramLink,
    TelegramLinkCode,
    TelegramMembership,
    TelegramPreference,
    TelegramVerification,
)

CATEGORIES = ("market", "news", "research", "health", "briefings")
LINK_CODE_TTL_MINUTES = 10
PRIORITY_RANK = {"LOW": 0, "NORMAL": 1, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
RANK_PRIORITY = {0: "LOW", 1: "NORMAL", 2: "HIGH", 3: "CRITICAL"}
DEFAULT_CATEGORIES = {name: True for name in CATEGORIES}
MESSAGE_LIMIT = 4096


class TelegramLinkError(ValueError):
    """User-facing linking failure (message safe to show in Telegram)."""


def normalize_priority(value: str | None) -> str:
    rank = PRIORITY_RANK.get(str(value or "NORMAL").upper(), 1)
    return RANK_PRIORITY[rank]


def priority_rank(value: str | None) -> int:
    return PRIORITY_RANK.get(str(value or "NORMAL").upper(), 1)


# --------------------------------------------------------------------------- #
# Linking
# --------------------------------------------------------------------------- #


def _code_digest(code: str, settings: Settings) -> str:
    return hash_token(code.strip().upper(), settings)


def create_link_code(db: Session, user_id: str, settings: Settings) -> tuple[str, datetime]:
    """Issue a fresh single-use code (plaintext returned once, never stored)."""
    now = utcnow()
    # Invalidate any outstanding codes for this user.
    outstanding = db.scalars(
        select(TelegramLinkCode).where(
            TelegramLinkCode.user_id == user_id,
            TelegramLinkCode.used_at.is_(None),
        )
    ).all()
    for row in outstanding:
        row.used_at = now
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no confusable 0/O, 1/I/L
    code = "".join(secrets.choice(alphabet) for _ in range(10))
    expires_at = now + timedelta(minutes=LINK_CODE_TTL_MINUTES)
    db.add(
        TelegramLinkCode(
            user_id=user_id,
            code_hash=_code_digest(code, settings),
            expires_at=expires_at,
        )
    )
    db.flush()
    return code, expires_at


def redeem_link_code(
    db: Session,
    settings: Settings,
    *,
    chat_id: str,
    telegram_user_id: str | None,
    username: str | None,
    code: str,
) -> TelegramLink:
    digest = _code_digest(code, settings)
    row = db.scalar(select(TelegramLinkCode).where(TelegramLinkCode.code_hash == digest))
    now = utcnow()
    if row is None or row.used_at is not None or _aware(row.expires_at) <= now:
        raise TelegramLinkError(
            "That linking code is invalid, expired, or already used. "
            "Generate a new code in MarketPulse (Settings -> Telegram) and try again."
        )
    chat = str(chat_id)
    # Common-bot model: there is one bot (one server-side token) for every
    # account, and the same Telegram chat may link to several accounts.
    # Each account's link row is separate and keeps its own preferences.
    link = db.scalar(select(TelegramLink).where(TelegramLink.user_id == row.user_id))
    if link is None:
        link = TelegramLink(user_id=row.user_id, chat_id=chat)
        db.add(link)
    link.chat_id = chat
    link.telegram_user_id = telegram_user_id
    link.telegram_username = username
    link.status = "linked"
    link.linked_at = now
    link.last_seen_at = now
    row.used_at = now
    db.flush()
    return link


def get_link_for_user(db: Session, user_id: str) -> TelegramLink | None:
    link = db.scalar(select(TelegramLink).where(TelegramLink.user_id == user_id))
    if link is not None and link.status == "linked":
        return link
    return None


def get_link_for_chat(db: Session, chat_id: str) -> TelegramLink | None:
    """Most recently linked account for this (possibly shared) chat."""
    return db.scalars(
        select(TelegramLink)
        .where(TelegramLink.chat_id == str(chat_id), TelegramLink.status == "linked")
        .order_by(TelegramLink.linked_at.desc(), TelegramLink.updated_at.desc())
    ).first()


def get_links_for_chat(db: Session, chat_id: str) -> list[TelegramLink]:
    """All accounts this chat is linked to (common-bot shared chats)."""
    return list(
        db.scalars(
            select(TelegramLink)
            .where(TelegramLink.chat_id == str(chat_id), TelegramLink.status == "linked")
            .order_by(TelegramLink.linked_at.desc(), TelegramLink.updated_at.desc())
        ).all()
    )


def touch_link(db: Session, link: TelegramLink) -> None:
    link.last_seen_at = utcnow()
    db.flush()


def unlink(db: Session, user_id: str) -> bool:
    link = db.scalar(select(TelegramLink).where(TelegramLink.user_id == user_id))
    if link is None or link.status != "linked":
        return False
    link.status = "unlinked"
    db.flush()
    return True


def unlink_chat(db: Session, chat_id: str) -> int:
    """Unlink this chat from every account (used by the /unlink command)."""
    links = get_links_for_chat(db, chat_id)
    for link in links:
        link.status = "unlinked"
    db.flush()
    return len(links)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# Per-account personal bots (encrypted tokens, independent of platform bot)
# --------------------------------------------------------------------------- #


def get_telegram_bot_config(db: Session, user_id: str) -> TelegramBotConfig | None:
    row = db.scalar(select(TelegramBotConfig).where(TelegramBotConfig.user_id == user_id))
    if row is not None and row.status == "active":
        return row
    return None


def resolve_telegram_token(db: Session, settings: Settings, user_id: str | None) -> str | None:
    """Personal bot token for this account, else the platform bot token.

    Resolution is strictly per-account: another account's personal token
    is never consulted.
    """
    if user_id:
        config = get_telegram_bot_config(db, user_id)
        if config is not None:
            from app.services.credentials import decrypt_credential

            try:
                return decrypt_credential(settings, config.encrypted_token)
            except ValueError:
                return None
    return settings.telegram_bot_token or None


def get_bot_client_for_user(db: Session, settings: Settings, user_id: str | None):
    from app.services.telegram_client import HttpxTelegramClient

    token = resolve_telegram_token(db, settings, user_id)
    return HttpxTelegramClient(settings, token_override=token)


# --------------------------------------------------------------------------- #
# Centralized group: individual identity verification + membership
# --------------------------------------------------------------------------- #

VERIFICATION_TTL_MINUTES = 5
VERIFICATION_RATE_LIMIT_PER_MINUTE = 3
INVITE_TTL_MINUTES = 10


class TelegramVerificationError(TelegramLinkError):
    """User-facing verification failure (safe to show in Telegram)."""


def _verification_digest(code: str, settings: Settings) -> str:
    key = (settings.telegram_verification_secret or settings.token_hash_pepper or "marketpulse-telegram").encode()
    return hmac_lib.new(key, code.strip().upper().encode(), hashlib.sha256).hexdigest()


def create_verification_code(db: Session, user_id: str, settings: Settings) -> tuple[str, datetime]:
    """Issue a fresh 5-minute single-use verification code (hash only stored).

    Rate-limited: at most VERIFICATION_RATE_LIMIT_PER_MINUTE codes per
    minute per account; previous unused codes are invalidated.
    """
    now = utcnow()
    from sqlalchemy import func as _func

    recent_count = db.scalar(
        select(_func.count()).select_from(TelegramVerification).where(
            TelegramVerification.user_id == user_id,
            TelegramVerification.created_at >= now - timedelta(minutes=1),
        )
    ) or 0
    if recent_count >= VERIFICATION_RATE_LIMIT_PER_MINUTE:
        raise TelegramVerificationError(
            "Too many verification codes requested. Wait a minute and try again."
        )
    outstanding = db.scalars(
        select(TelegramVerification).where(
            TelegramVerification.user_id == user_id,
            TelegramVerification.used_at.is_(None),
        )
    ).all()
    for row in outstanding:
        row.used_at = now
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    code = "".join(secrets.choice(alphabet) for _ in range(10))
    expires_at = now + timedelta(minutes=VERIFICATION_TTL_MINUTES)
    db.add(
        TelegramVerification(
            user_id=user_id,
            code_hash=_verification_digest(code, settings),
            expires_at=expires_at,
        )
    )
    db.flush()
    return code, expires_at


def get_identity_for_user(db: Session, user_id: str) -> TelegramIdentity | None:
    row = db.scalar(select(TelegramIdentity).where(TelegramIdentity.user_id == user_id))
    if row is not None and row.status == "verified":
        return row
    return None


def get_identity_for_telegram_user(db: Session, telegram_user_id: str) -> TelegramIdentity | None:
    row = db.scalar(
        select(TelegramIdentity).where(
            TelegramIdentity.telegram_user_id == str(telegram_user_id),
            TelegramIdentity.status == "verified",
        )
    )
    return row


def redeem_verification_code(
    db: Session,
    settings: Settings,
    *,
    telegram_user_id: str,
    username: str | None,
    code: str,
) -> TelegramIdentity:
    """Bind a Telegram identity to the account that issued the code.

    Raises TelegramVerificationError with a generic message on any failure
    (never reveals which account a code belongs to).
    """
    generic = (
        "That verification code is invalid, expired, or already used. "
        "Generate a new code in MarketPulse Settings -> Telegram and try again."
    )
    digest = _verification_digest(code, settings)
    row = db.scalar(select(TelegramVerification).where(TelegramVerification.code_hash == digest))
    now = utcnow()
    if row is None:
        raise TelegramVerificationError(generic)
    if row.used_at is not None or _aware(row.expires_at) <= now:
        row.attempts += 1
        db.flush()
        raise TelegramVerificationError(generic)
    tg_id = str(telegram_user_id)
    existing_for_telegram = get_identity_for_telegram_user(db, tg_id)
    if existing_for_telegram is not None and existing_for_telegram.user_id != row.user_id:
        row.attempts += 1
        db.flush()
        raise TelegramVerificationError(
            "This Telegram identity is already verified for a different MarketPulse account."
        )
    existing_for_user = get_identity_for_user(db, row.user_id)
    if existing_for_user is not None and existing_for_user.telegram_user_id != tg_id:
        row.attempts += 1
        db.flush()
        raise TelegramVerificationError(
            "This account is already verified with a different Telegram identity. "
            "Unlink it in MarketPulse Settings -> Telegram first if you want to rebind."
        )
    identity = existing_for_user
    if identity is None:
        identity = TelegramIdentity(user_id=row.user_id, telegram_user_id=tg_id, status="verified")
        db.add(identity)
    identity.telegram_username = username
    identity.status = "verified"
    identity.verified_at = now
    identity.last_seen_at = now
    row.used_at = now
    db.flush()
    return identity


def revoke_identity(db: Session, user_id: str) -> bool:
    """Explicit unlink: revoke this account's identity + membership."""
    identity = db.scalar(select(TelegramIdentity).where(TelegramIdentity.user_id == user_id))
    if identity is None or identity.status != "verified":
        return False
    identity.status = "revoked"
    membership = db.scalar(select(TelegramMembership).where(TelegramMembership.user_id == user_id))
    if membership is not None and membership.status != "revoked":
        membership.status = "revoked"
        membership.revoked_at = utcnow()
    db.flush()
    return True


def get_membership_for_user(db: Session, user_id: str) -> TelegramMembership | None:
    return db.scalar(select(TelegramMembership).where(TelegramMembership.user_id == user_id))


async def expire_membership_invite_if_needed(db: Session, settings: Settings, membership: TelegramMembership | None, client=None) -> None:
    """Mark an expired pending invitation as expired and revoke the link."""
    if membership is None or membership.status != "invited":
        return
    if membership.invite_expires_at is None or _aware(membership.invite_expires_at) > utcnow():
        return
    link = membership.invite_link
    group_id = (settings.telegram_group_chat_id or "").strip()
    membership.status = "expired"
    membership.invite_link = None
    db.flush()
    if link and group_id:
        try:
            from app.services.telegram_client import HttpxTelegramClient
            c = client or HttpxTelegramClient(settings)
            await c.revoke_chat_invite_link(group_id, link)
        except Exception:
            pass
    logger.info("telegram.invite_expired user_id=%s", sanitize_log_text(membership.user_id))


async def create_group_invitation(db: Session, settings: Settings, identity: TelegramIdentity, client=None) -> str | None:
    """Create a restricted join-request invite for a verified identity.

    One pending invitation per membership: any previous unconsumed link is
    revoked first. Returns the link (delivered to the account's email by
    the caller - never via DM/API response). Raises TelegramError if the
    group/bot cannot create it.
    """
    from app.services.telegram_client import HttpxTelegramClient

    group_id = (settings.telegram_group_chat_id or "").strip()
    if not group_id:
        return None
    client = client or HttpxTelegramClient(settings)
    membership = get_membership_for_user(db, identity.user_id)
    if membership is not None and membership.invite_link and membership.status in ("invited", "join_requested", "declined", "expired"):
        try:
            await client.revoke_chat_invite_link(group_id, membership.invite_link)
            logger.info("telegram.invite_revoked_previous user_id=%s", sanitize_log_text(identity.user_id))
        except Exception:
            pass  # best effort: the new link still supersedes via expiry/status
    expires_at = utcnow() + timedelta(minutes=INVITE_TTL_MINUTES)
    link = await client.create_chat_invite_link(
        group_id,
        expire_date=int(expires_at.timestamp()),
        member_limit=1,
        creates_join_request=True,
        name=f"verify-{identity.user_id[:8]}",
    )
    invite_link = str(link.get("invite_link") or "") or None
    if membership is None:
        membership = TelegramMembership(user_id=identity.user_id, group_chat_id=group_id)
        db.add(membership)
    membership.telegram_user_id = identity.telegram_user_id
    membership.group_chat_id = group_id
    membership.status = "invited"
    membership.invite_link = invite_link
    membership.invite_expires_at = expires_at
    db.flush()
    return invite_link


# --------------------------------------------------------------------------- #
# Preferences
# --------------------------------------------------------------------------- #


def get_preferences(db: Session, user_id: str) -> TelegramPreference:
    row = db.scalar(select(TelegramPreference).where(TelegramPreference.user_id == user_id))
    if row is None:
        row = TelegramPreference(
            user_id=user_id,
            enabled=True,
            paused=False,
            categories=dict(DEFAULT_CATEGORIES),
            min_price_move_pct=5.0,
            minimum_priority="NORMAL",
            quiet_hours_start=None,
            quiet_hours_end=None,
            timezone="Asia/Kolkata",
            digest_frequency="daily",
            cooldown_minutes=60,
        )
        db.add(row)
        db.flush()
    if not isinstance(row.categories, dict):
        row.categories = dict(DEFAULT_CATEGORIES)
    return row


def validate_timezone(name: str | None) -> str:
    candidate = (name or "Asia/Kolkata").strip()
    try:
        ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError):
        raise TelegramLinkError(f"Unknown timezone {candidate!r}. Use an IANA name like Asia/Kolkata.")
    return candidate


# --------------------------------------------------------------------------- #
# Formatting (Telegram HTML; everything user/source-derived is escaped)
# --------------------------------------------------------------------------- #


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def format_message(title: str, sections: list[tuple[str | None, str]], *, footer: str | None = None) -> str:
    parts = [f"<b>{esc(title)}</b>"]
    for label, body in sections:
        body = (body or "").strip()
        if not body:
            continue
        if label:
            parts.append(f"<b>{esc(label)}:</b>\n{body}")
        else:
            parts.append(body)
    if footer:
        parts.append(f"<i>{esc(footer)}</i>")
    return "\n\n".join(parts)


def split_message(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """Split on line boundaries; hard-wrap any single over-long line."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        pieces = [line[i: i + limit] for i in range(0, len(line), limit)] if len(line) > limit else [line]
        for piece in pieces:
            candidate = f"{current}\n{piece}" if current else piece
            if len(candidate) > limit and current:
                chunks.append(current)
                current = piece
            else:
                current = candidate
    if current:
        chunks.append(current)
    return chunks


def format_timestamp(value: datetime | None, timezone_name: str | None = None) -> str:
    if value is None:
        return "unknown"
    aware = _aware(value)
    try:
        tz = ZoneInfo(timezone_name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    local = aware.astimezone(tz)
    offset = local.strftime("%z")
    offset_text = f"{offset[:3]}:{offset[3:]}" if len(offset) == 5 else offset
    return f"{local.strftime('%Y-%m-%d %H:%M')} {local.strftime('%Z')} (UTC{offset_text})"


def constant_time_code_match(candidate: str, settings: Settings, expected_digest: str) -> bool:
    """Compare digests in constant time (defence in depth for link codes)."""
    return constant_time_equal(_code_digest(candidate, settings), expected_digest)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
