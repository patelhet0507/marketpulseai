"""User accounts, sessions, personal resources, audit and tokens."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

BOOTSTRAP_OWNER_ID = "00000000-0000-4000-8000-000000000001"


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_email", "email", unique=True),
        Index("ix_users_role", "role"),
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="VIEWER")
    # Permanent platform-owner designation (separate from role/profile).
    # Set only by the idempotent bootstrap (CLI promote-owner); the API
    # cannot demote or deactivate a platform owner.
    is_platform_owner: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderCredential(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One account's encrypted third-party provider credential.

    Plaintext is never stored or returned by the API (masked hint only).
    Unique per (user, provider, label) so two accounts can configure the
    same provider completely independently.
    """

    __tablename__ = "provider_credentials"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", "label", name="uq_provider_credentials_user_provider_label"),
        Index("ix_provider_credentials_user_provider", "user_id", "provider"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)  # alpha_vantage|finnhub|openai|...
    label: Mapped[str] = mapped_column(String(128), nullable=False, default="default")
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    masked_hint: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")  # active|disabled
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RefreshToken(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Single-use refresh-token family with revocation and reuse detection."""

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_tokens_family_id", "family_id"),
        Index("ix_refresh_tokens_user_created", "user_id", "created_at"),
        Index("ix_refresh_tokens_user_id", "user_id"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    family_id: Mapped[str] = mapped_column(String(36), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_by_id: Mapped[str | None] = mapped_column(String(36))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))


class PasswordResetToken(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One-time reset token; delivery is out-of-band (architectural hook)."""

    __tablename__ = "password_reset_tokens"
    __table_args__ = (Index("ix_password_reset_tokens_user_id", "user_id"),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Watchlist(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "watchlists"
    __table_args__ = (Index("ix_watchlists_user_id", "user_id"),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    is_scalper: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    items: Mapped[list["WatchlistItem"]] = relationship(back_populates="watchlist", cascade="all, delete-orphan")


class WatchlistItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "watchlist_items"
    __table_args__ = (UniqueConstraint("watchlist_id", "instrument_id", name="uq_watchlist_item"),)

    watchlist_id: Mapped[str] = mapped_column(ForeignKey("watchlists.id", ondelete="CASCADE"), nullable=False)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    watchlist: Mapped[Watchlist] = relationship(back_populates="items")


class Notification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_id", "user_id"),
        Index("ix_notifications_created", "created_at"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    event_id: Mapped[str | None] = mapped_column(ForeignKey("news_events.id"))
    prediction_id: Mapped[str | None] = mapped_column(ForeignKey("predictions.id"))
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[str] = mapped_column(String(16), default="LOW")  # CRITICAL|HIGH|MEDIUM|LOW
    channel: Mapped[str] = mapped_column(String(16), default="dashboard")  # dashboard|push
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|sent|suppressed|failed
    # Globally unique; per-user scoping is encoded as "<user_id>:<key>".
    dedup_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)


class UserSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "user_settings"
    __table_args__ = (
        UniqueConstraint("user_id", "key", name="uq_user_settings_user_key"),
        Index("ix_user_settings_user_key", "user_id", "key"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    value: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


class SavedResearch(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Private user bookmarks for research reports, predictions and experiments."""

    __tablename__ = "saved_research"
    __table_args__ = (
        UniqueConstraint("user_id", "resource_type", "resource_id", name="uq_saved_research_target"),
        Index("ix_saved_research_user", "user_id", "created_at"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(36), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)


class ReviewAction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only human review decision.

    ``original_value`` is a server-captured snapshot taken at review time; the
    source rows are never overwritten by a review.
    """

    __tablename__ = "review_actions"
    __table_args__ = (Index("ix_review_actions_item", "item_type", "item_id"),)

    item_type: Mapped[str] = mapped_column(String(32), nullable=False)  # mapping|event_classification|source_quality
    item_id: Mapped[str] = mapped_column(String(36), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)  # CONFIRM|CORRECT|REJECT
    original_value: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    corrected_value: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    reviewer: Mapped[str] = mapped_column(String(128), nullable=False)


class AuditLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_created", "created_at"),
        Index("ix_audit_logs_action_created", "action", "created_at"),
        Index("ix_audit_logs_correlation_id", "correlation_id"),
        Index("ix_audit_logs_user_id", "user_id"),
    )

    actor: Mapped[str] = mapped_column(String(128), default="system")
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[str | None] = mapped_column(String(36))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    ip_address: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16), default="SUCCESS")  # SUCCESS|FAILURE|DENIED
    correlation_id: Mapped[str | None] = mapped_column(String(64))


class DisclaimerAcknowledgement(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One SEBI disclaimer acknowledgement per login session family.

    Keyed by the refresh-token *family* (stable across access-token refresh
    rotations, new on every fresh login), so a user acknowledges exactly once
    per login: never re-prompted mid-session, always re-prompted on the next
    login. Rows are per-user; account isolation is structural.
    """

    __tablename__ = "disclaimer_acknowledgements"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "family_id", "disclaimer_version",
            name="uq_disclaimer_ack_user_family_version",
        ),
        Index("ix_disclaimer_ack_user_family", "user_id", "family_id"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    family_id: Mapped[str] = mapped_column(String(36), nullable=False)
    session_id: Mapped[str | None] = mapped_column(String(36))
    disclaimer_version: Mapped[str] = mapped_column(String(16), nullable=False, default="1")
    acknowledged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ApiToken(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Hashed scoped token. The plaintext token is shown exactly once."""

    __tablename__ = "api_tokens"
    __table_args__ = (Index("ix_api_tokens_user_id", "user_id"),)

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    prefix: Mapped[str | None] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(24), default="worker")  # worker|personal
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    scopes: Mapped[list[str]] = mapped_column(JSONType, default=list)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_ip: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(Text)
    rotated_from_id: Mapped[str | None] = mapped_column(String(36))
