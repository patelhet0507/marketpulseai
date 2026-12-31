"""Telegram bot account links, linking codes, preferences and deliveries.

Security shape:
- Only a short-lived, single-use code (stored as a SHA-256 hash) can bind a
  Telegram chat to a MarketPulse account. Knowing a username proves nothing.
- Chat ids live only in this table, are never returned by the API (the
  frontend shows linked/username status), and every query is scoped by user.
- Preferences and delivery history are per-user rows; dispatchers must join
  through the link so one user can never receive another user's alerts.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin


class TelegramLink(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "telegram_links"
    __table_args__ = (
        Index("ix_telegram_links_user_id", "user_id", unique=True),
        Index("ix_telegram_links_chat_id", "chat_id"),
        # One common bot for all accounts: the same Telegram chat may be
        # linked to several accounts (the row is still unique per user).
        UniqueConstraint("user_id", "chat_id", name="uq_telegram_link_user_chat"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    telegram_user_id: Mapped[str | None] = mapped_column(String(64))
    telegram_username: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="linked", nullable=False)  # linked|unlinked
    linked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TelegramBotConfig(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An account's OWN telegram bot (encrypted token), independent of every
    other account and of the platform bot. Absence means the account uses
    the platform bot (TELEGRAM_BOT_TOKEN) when one is configured."""

    __tablename__ = "telegram_bot_configs"
    __table_args__ = (Index("ix_telegram_bot_configs_user_id", "user_id", unique=True),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    encrypted_token: Mapped[str] = mapped_column(Text, nullable=False)
    webhook_secret_hash: Mapped[str | None] = mapped_column(String(64))
    bot_username: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)  # active|disabled
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TelegramLinkCode(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Single-use, expiring ownership proof; only the hash is ever stored."""

    __tablename__ = "telegram_link_codes"
    __table_args__ = (Index("ix_telegram_link_codes_hash", "code_hash", unique=True),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class TelegramIdentity(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A verified Telegram identity bound to exactly one MarketPulse account.

    Binding is by Telegram's numeric user id (from authenticated updates),
    never by username. Both directions are unique: one identity per
    account, one account per identity (rebind requires explicit unlink).
    """

    __tablename__ = "telegram_identities"
    __table_args__ = (
        Index("ix_telegram_identities_user_id", "user_id", unique=True),
        Index("ix_telegram_identities_telegram_user_id", "telegram_user_id", unique=True),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    telegram_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    telegram_username: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="verified", nullable=False)  # verified|revoked
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TelegramVerification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Single-use, expiring identity verification code (HMAC hash only)."""

    __tablename__ = "telegram_verifications"
    __table_args__ = (Index("ix_telegram_verifications_code_hash", "code_hash", unique=True),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class TelegramMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Private-group membership lifecycle for one verified identity."""

    __tablename__ = "telegram_memberships"
    __table_args__ = (
        UniqueConstraint("user_id", "group_chat_id", name="uq_telegram_membership_user_group"),
        Index("ix_telegram_memberships_telegram_user_id", "telegram_user_id"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    telegram_user_id: Mapped[str | None] = mapped_column(String(64))
    group_chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="invited", nullable=False)
    # invited|join_requested|joined|revoked|expired|declined
    invite_link: Mapped[str | None] = mapped_column(String(512))
    invite_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TelegramGroupDelivery(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One centralized-group delivery row (idempotent per dedup key)."""

    __tablename__ = "telegram_group_deliveries"
    __table_args__ = (
        UniqueConstraint("dedup_key", name="uq_telegram_group_delivery_dedup"),
        Index("ix_telegram_group_deliveries_pending", "status", "scheduled_for"),
    )

    notification_id: Mapped[str | None] = mapped_column(ForeignKey("notifications.id"))
    group_chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    priority: Mapped[str] = mapped_column(String(16), default="NORMAL", nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    provider_message_id: Mapped[str | None] = mapped_column(String(64))
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)


class TelegramPreference(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "telegram_preferences"
    __table_args__ = (Index("ix_telegram_preferences_user_id", "user_id", unique=True),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # {"market": true, "news": true, "research": true, "health": true, "briefings": true}
    categories: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    min_price_move_pct: Mapped[float] = mapped_column(Float, default=5.0, nullable=False)
    # CRITICAL|HIGH|NORMAL|LOW (MEDIUM accepted as a NORMAL alias on input)
    minimum_priority: Mapped[str] = mapped_column(String(16), default="NORMAL", nullable=False)
    quiet_hours_start: Mapped[str | None] = mapped_column(String(5))
    quiet_hours_end: Mapped[str | None] = mapped_column(String(5))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", nullable=False)
    digest_frequency: Mapped[str] = mapped_column(String(16), default="daily", nullable=False)  # off|daily|weekly
    cooldown_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)


class TelegramDelivery(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One alert delivery attempt history row per (user, dedup key, send cycle).

    ``dedup_key`` is unique per user so re-running producers is idempotent.
    """

    __tablename__ = "telegram_deliveries"
    __table_args__ = (
        UniqueConstraint("user_id", "dedup_key", name="uq_telegram_delivery_dedup"),
        Index("ix_telegram_deliveries_pending", "status", "scheduled_for"),
        Index("ix_telegram_deliveries_user_created", "user_id", "created_at"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    link_id: Mapped[str | None] = mapped_column(ForeignKey("telegram_links.id"))
    category: Mapped[str] = mapped_column(String(16), nullable=False)  # market|news|research|health|briefings|system
    priority: Mapped[str] = mapped_column(String(16), default="NORMAL", nullable=False)  # CRITICAL|HIGH|NORMAL|LOW
    dedup_key: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    # pending|sent|failed|suppressed  (suppressed = paused/quiet/cooldown/priority/category)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    provider_message_id: Mapped[str | None] = mapped_column(String(64))
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)


class TelegramDisclaimerDelivery(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One SEBI disclaimer delivery row per (account, calendar day, version).

    The unique constraint is the idempotency guard: ensure-phase inserts are
    conflict-tolerant, so backend restarts, repeated scheduler runs and
    concurrent scheduler instances can never create a second row (hence
    never a second send) for the same user and day. ``delivery_date`` is the
    calendar day in the recipient's timezone (Asia/Kolkata by default).
    """

    __tablename__ = "telegram_disclaimer_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "delivery_date", "disclaimer_version",
            name="uq_telegram_disclaimer_user_date",
        ),
        Index("ix_telegram_disclaimer_pending", "status", "scheduled_for"),
        Index("ix_telegram_disclaimer_user_date", "user_id", "delivery_date"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    link_id: Mapped[str | None] = mapped_column(ForeignKey("telegram_links.id", ondelete="SET NULL"))
    telegram_user_id: Mapped[str | None] = mapped_column(String(64))
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    delivery_date: Mapped[date] = mapped_column(Date, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", nullable=False)
    disclaimer_version: Mapped[str] = mapped_column(String(16), default="1", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    # pending|sent|failed|suppressed|expired
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    provider_message_id: Mapped[str | None] = mapped_column(String(64))
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
