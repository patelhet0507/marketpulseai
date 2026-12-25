"""Minimal Telegram Bot API client over httpx (already a project dependency).

``python-telegram-bot`` is not part of this environment, so the bot talks to
the Bot API directly: sendMessage/getUpdates/setWebhook are single POSTs.
The surface (``send_message``, ``get_updates``, webhook management) mirrors
what a bot framework would expose, so swapping implementations later does
not touch command or dispatch code.

Safety rules enforced here:
- The bot token comes only from settings (environment) - never hardcode it.
- Error messages are sanitized and the token is scrubbed before any log or
  delivery row can see them (httpx exception text often embeds the URL,
  which contains the token).
- HTTP 429 responses surface Telegram's ``retry_after`` as a typed error so
  the dispatcher can back off instead of flooding.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.core.config import Settings
from app.core.logging import sanitize_log_text

API_BASE = "https://api.telegram.org"


class TelegramError(Exception):
    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class TelegramUnavailable(TelegramError):
    """Bot token not configured (or client used without one)."""


class TelegramRateLimited(TelegramError):
    """Telegram asked us to slow down; retry after ``retry_after`` seconds."""


def _scrub(text: str, token: str) -> str:
    cleaned = str(sanitize_log_text(text))[:2000]
    if token:
        cleaned = cleaned.replace(token, "[REDACTED]")
        cleaned = cleaned.replace(f"bot{token}", "bot[REDACTED]")
    return cleaned


class HttpxTelegramClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None, *, token_override: str | None = None):
        self.settings = settings
        # Per-account personal bots pass their own decrypted token here;
        # everyone else uses the platform bot from settings.
        self._token = (token_override or settings.telegram_bot_token or "")
        self._http = http

    @property
    def configured(self) -> bool:
        return bool(self._token)

    async def _call(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        if not self._token:
            raise TelegramUnavailable(
                "Telegram bot is not configured. Set TELEGRAM_BOT_TOKEN in the backend environment."
            )
        url = f"{API_BASE}/bot{self._token}/{method}"
        owns_client = self._http is None
        client = self._http or httpx.AsyncClient(timeout=float(self.settings.http_timeout_seconds))
        try:
            response = await client.post(url, json=payload or {})
        except Exception as exc:  # network errors embed the token in the URL
            raise TelegramError(_scrub(f"Telegram request failed: {exc}", self._token)) from None
        finally:
            if owns_client:
                await client.aclose()
        try:
            data = response.json()
        except Exception:
            data = {}
        if response.status_code == 429:
            retry_after = None
            try:
                retry_after = float(((data.get("parameters") or {}).get("retry_after") or 60))
            except (TypeError, ValueError):
                retry_after = 60.0
            raise TelegramRateLimited(
                _scrub(f"Telegram rate limit (429), retry after {retry_after:.0f}s", self._token),
                retry_after=retry_after,
            )
        if response.status_code >= 400 or not data.get("ok", False):
            description = _scrub(str(data.get("description") or response.text or "Telegram API error"), self._token)
            raise TelegramError(f"Telegram API error {response.status_code}: {description}")
        return data.get("result")

    async def send_message(self, chat_id: str | int, text: str, *, parse_mode: str | None = "HTML") -> dict:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        result = await self._call("sendMessage", payload)
        return result if isinstance(result, dict) else {}

    async def get_updates(self, offset: int | None = None, timeout: int = 0) -> list[dict]:
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        result = await self._call("getUpdates", payload)
        return result if isinstance(result, list) else []

    async def set_webhook(self, url: str, *, secret_token: str | None = None) -> Any:
        payload: dict[str, Any] = {"url": url, "allowed_updates": ["message"]}
        if secret_token:
            payload["secret_token"] = secret_token
        return await self._call("setWebhook", payload)

    async def delete_webhook(self) -> Any:
        return await self._call("deleteWebhook", {})

    async def get_webhook_info(self) -> dict:
        result = await self._call("getWebhookInfo", {})
        return result if isinstance(result, dict) else {}

    async def get_me(self) -> dict:
        result = await self._call("getMe", {})
        return result if isinstance(result, dict) else {}

    async def create_chat_invite_link(
        self,
        chat_id: str,
        *,
        expire_date: int | None = None,
        member_limit: int | None = None,
        creates_join_request: bool = False,
        name: str | None = None,
    ) -> dict:
        payload: dict[str, Any] = {"chat_id": chat_id, "creates_join_request": creates_join_request}
        if expire_date is not None:
            payload["expire_date"] = expire_date
        if member_limit is not None:
            payload["member_limit"] = member_limit
        if name:
            payload["name"] = name
        result = await self._call("createChatInviteLink", payload)
        return result if isinstance(result, dict) else {}

    async def revoke_chat_invite_link(self, chat_id: str, invite_link: str) -> bool:
        await self._call("revokeChatInviteLink", {"chat_id": chat_id, "invite_link": invite_link})
        return True

    async def approve_chat_join_request(self, chat_id: str, user_id: str | int) -> bool:
        await self._call("approveChatJoinRequest", {"chat_id": chat_id, "user_id": user_id})
        return True

    async def decline_chat_join_request(self, chat_id: str, user_id: str | int) -> bool:
        await self._call("declineChatJoinRequest", {"chat_id": chat_id, "user_id": user_id})
        return True

    async def ban_chat_member(self, chat_id: str, user_id: str | int) -> bool:
        await self._call("banChatMember", {"chat_id": chat_id, "user_id": user_id})
        return True

    async def unban_chat_member(self, chat_id: str, user_id: str | int) -> bool:
        await self._call("unbanChatMember", {"chat_id": chat_id, "user_id": user_id, "only_if_banned": True})
        return True


def get_telegram_client(settings: Settings) -> HttpxTelegramClient:
    return HttpxTelegramClient(settings)
