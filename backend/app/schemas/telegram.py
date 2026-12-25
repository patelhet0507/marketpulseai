"""Telegram integration schemas.

Chat ids and the bot token are never part of any response schema.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORMBase


class TelegramPreferenceOut(ORMBase):
    enabled: bool = True
    paused: bool = False
    categories: dict = Field(default_factory=dict)
    min_price_move_pct: float = 5.0
    minimum_priority: str = "NORMAL"
    quiet_hours_start: str | None = None
    quiet_hours_end: str | None = None
    timezone: str = "Asia/Kolkata"
    digest_frequency: str = "daily"
    cooldown_minutes: int = 60


class TelegramPreferenceUpdate(BaseModel):
    enabled: bool | None = None
    paused: bool | None = None
    categories: dict[str, bool] | None = None
    min_price_move_pct: float | None = Field(default=None, ge=0, le=100)
    minimum_priority: Literal["CRITICAL", "HIGH", "NORMAL", "MEDIUM", "LOW"] | None = None
    quiet_hours_start: str | None = None
    quiet_hours_end: str | None = None
    timezone: str | None = Field(default=None, max_length=64)
    digest_frequency: Literal["off", "daily", "weekly"] | None = None
    cooldown_minutes: int | None = Field(default=None, ge=0, le=10080)


class TelegramStatusOut(BaseModel):
    configured: bool
    mode: str
    # The platform bot is shared; accounts may instead connect their OWN bot.
    shared_bot: bool = True
    bot_username: str | None = None
    personal_bot_configured: bool = False
    using_platform_bot: bool = True
    identity_verified: bool = False
    verified_telegram_id_masked: str | None = None
    membership_status: str | None = None
    linked: bool
    username: str | None = None
    linked_at: datetime | None = None
    last_seen_at: datetime | None = None
    preferences: TelegramPreferenceOut | None = None
    note: str


class TelegramLinkCodeOut(BaseModel):
    code: str
    expires_at: datetime
    note: str = "Enter this code in Telegram as /link CODE within 10 minutes. It can be used once and is never shown again."


class TelegramDeliveryOut(ORMBase):
    id: str
    category: str
    priority: str
    title: str
    body: str
    status: str
    attempts: int
    last_error: str | None = None
    scheduled_for: datetime
    sent_at: datetime | None = None
    created_at: datetime


class TelegramBotTokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=256)


class TelegramBotTokenOut(BaseModel):
    personal_configured: bool
    bot_username: str | None = None
    using_platform_bot: bool = True
    # Returned once, only when a personal webhook secret was generated.
    webhook_secret: str | None = None


class TelegramTestOut(BaseModel):
    queued: bool
    detail: str
    delivery_id: str | None = None


class TelegramWebhookSetRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class TelegramBroadcastOut(BaseModel):
    success: bool
    sent_to_users: int
    sent_to_group: bool
    total_recipients: int
    detail: str | None = None


class TelegramSetupStatusOut(BaseModel):
    """Safe diagnostics: presence/state only - never tokens, secrets or chat ids."""

    configured: bool
    mode: str
    telegram_api: dict = Field(default_factory=dict)
    webhook: dict = Field(default_factory=dict)
    database: str
    worker: dict = Field(default_factory=dict)
    dispatcher: dict = Field(default_factory=dict)
