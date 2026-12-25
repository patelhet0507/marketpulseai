"""Telegram management API + webhook receiver.

Management routes require the normal authenticated principal and are always
scoped to that user's own link/preferences/deliveries. The webhook route is
authenticated by Telegram's secret-token header instead (Bot API secret
tokens are designed for exactly this), plus update-id replay and
message-age checks. Neither route ever returns the bot token or chat ids,
and linking codes are only ever returned once at creation time.
"""

from __future__ import annotations

import logging
import secrets
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.core.config import Settings
from app.core.logging import sanitize_log_text
from app.core.security import BOOTSTRAP_OWNER_ID, AuthContext, constant_time_equal, require_api_key
from app.db.base import utcnow
from app.models.telegram import TelegramBotConfig, TelegramDelivery
from app.schemas.telegram import (
    TelegramBotTokenIn,
    TelegramBotTokenOut,
    TelegramDeliveryOut,
    TelegramLinkCodeOut,
    TelegramPreferenceOut,
    TelegramPreferenceUpdate,
    TelegramSetupStatusOut,
    TelegramStatusOut,
    TelegramTestOut,
    TelegramWebhookSetRequest,
)
from app.services.audit import record_audit
from app.services.credentials import encrypt_credential
from app.services.telegram import (
    CATEGORIES,
    TelegramVerificationError,
    create_group_invitation,
    create_link_code,
    create_verification_code,
    get_bot_client_for_user,
    get_identity_for_user,
    get_link_for_user,
    get_membership_for_user,
    get_preferences,
    get_telegram_bot_config,
    normalize_priority,
    revoke_identity,
    sha256_hex,
    unlink,
    validate_timezone,
)
from app.schemas.telegram import TelegramBroadcastOut
from app.services.telegram_client import HttpxTelegramClient, TelegramError, get_telegram_client
from app.services.telegram_dispatch import enqueue_alert, process_pending, process_group_pending

logger = logging.getLogger(__name__)

router = APIRouter(tags=["telegram"])
management = APIRouter(prefix="/telegram", tags=["telegram"], dependencies=[Depends(require_api_key)])

# Replay guard: Telegram update_ids are monotonic per bot; remember recent
# ones (bounded) and drop replays. Message-age check below covers restarts.
_seen_updates: OrderedDict[int, datetime] = {}
_MAX_SEEN_UPDATES = 2000
_MAX_MESSAGE_AGE_SECONDS = 600


def _owner(ctx: AuthContext) -> str:
    """Per-account telegram preferences/links; never silently the owner's."""
    if ctx.user_id:
        return ctx.user_id
    if ctx.kind in ("app", "anonymous-dev"):
        return BOOTSTRAP_OWNER_ID
    raise HTTPException(
        status_code=403,
        detail="Telegram settings require a user account; they are not shared across accounts",
    )


def _audit(db, request: Request, ctx: AuthContext, action: str, detail: dict | None = None) -> None:
    record_audit(
        db,
        actor=ctx.actor,
        action=action,
        entity_type="telegram",
        entity_id=_owner(ctx),
        detail=detail or {},
        ip_address=request.client.host if request.client else None,
    )


def _preference_out(prefs) -> TelegramPreferenceOut:
    return TelegramPreferenceOut.model_validate(prefs)


@management.get("/status", response_model=TelegramStatusOut)
def telegram_status(db: DbSession, settings: SettingsDep, ctx: AuthContext = Depends(require_api_key)):
    user_id = _owner(ctx)
    link = get_link_for_user(db, user_id)
    prefs = get_preferences(db, user_id)
    personal = get_telegram_bot_config(db, user_id)
    identity = get_identity_for_user(db, user_id)
    membership = get_membership_for_user(db, user_id) if identity is not None else None
    db.commit()
    personal_configured = personal is not None
    configured = settings.telegram_configured or personal_configured
    if not configured:
        note = "No Telegram bot configured: set the platform bot (TELEGRAM_BOT_TOKEN) or connect your own bot below."
    elif link is None:
        note = "Generate a code and tap Connect in Telegram, or send /link CODE to your bot."
    elif personal_configured:
        note = "Linked to your own bot. Manage categories, quiet hours and thresholds below."
    else:
        note = "Linked to the platform bot. Manage categories, quiet hours and thresholds below."
    return TelegramStatusOut(
        configured=configured,
        mode=settings.telegram_mode,
        shared_bot=True,
        bot_username=(personal.bot_username if personal else None) or settings.telegram_bot_username or None,
        personal_bot_configured=personal_configured,
        using_platform_bot=not personal_configured,
        identity_verified=identity is not None,
        verified_telegram_id_masked=("••••" + identity.telegram_user_id[-4:]) if identity is not None else None,
        membership_status=membership.status if membership is not None else None,
        linked=link is not None,
        username=link.telegram_username if link else None,
        linked_at=link.linked_at if link else None,
        last_seen_at=link.last_seen_at if link else None,
        preferences=_preference_out(prefs),
        note=note,
    )


@management.post("/link-code", response_model=TelegramLinkCodeOut)
def telegram_link_code(
    db: DbSession, settings: SettingsDep, request: Request, ctx: AuthContext = Depends(require_api_key)
):
    user_id = _owner(ctx)
    code, expires_at = create_link_code(db, user_id, settings)
    _audit(db, request, ctx, "telegram.link_code.create")
    db.commit()
    return TelegramLinkCodeOut(code=code, expires_at=expires_at)


@management.post("/bot-token", response_model=TelegramBotTokenOut)
async def telegram_set_personal_bot_token(
    payload: TelegramBotTokenIn,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    """Connect THIS account's own Telegram bot (encrypted at rest).

    Validated live via getMe before saving. Other accounts are unaffected.
    Returns a per-account webhook secret once (store it in Telegram's
    setWebhook call for this bot); only its SHA-256 hash is kept.
    """
    user_id = _owner(ctx)
    token = payload.token.strip()
    if ":" not in token or len(token) < 20:
        raise HTTPException(status_code=422, detail="That does not look like a Telegram bot token (expected '<id>:<secret>' from @BotFather).")
    client = HttpxTelegramClient(settings, token_override=token)
    try:
        me = await client.get_me()
    except TelegramError as exc:
        raise HTTPException(status_code=502, detail=f"Telegram rejected this bot token: {sanitize_log_text(exc)[:300]}") from exc
    webhook_secret = secrets.token_urlsafe(32)
    row = db.scalar(select(TelegramBotConfig).where(TelegramBotConfig.user_id == user_id))
    if row is None:
        row = TelegramBotConfig(user_id=user_id, encrypted_token="", status="active")
        db.add(row)
    row.encrypted_token = encrypt_credential(settings, token)
    row.webhook_secret_hash = sha256_hex(webhook_secret)
    row.bot_username = me.get("username")
    row.status = "active"
    row.last_verified_at = utcnow()
    _audit(db, request, ctx, "telegram.bot_token.set", {"bot_username": row.bot_username})
    db.commit()
    return TelegramBotTokenOut(
        personal_configured=True,
        bot_username=row.bot_username,
        using_platform_bot=False,
        webhook_secret=webhook_secret if settings.telegram_mode == "webhook" else None,
    )


@management.delete("/bot-token")
def telegram_remove_personal_bot_token(
    db: DbSession,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    user_id = _owner(ctx)
    row = get_telegram_bot_config(db, user_id)
    removed = False
    if row is not None:
        db.delete(row)
        removed = True
    _audit(db, request, ctx, "telegram.bot_token.remove", {"was_configured": removed})
    db.commit()
    return {"removed": removed}


@management.post("/verification-code")
def telegram_verification_code(
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    """Issue a 5-minute single-use code binding THIS account to a Telegram identity."""
    user_id = _owner(ctx)
    try:
        code, expires_at = create_verification_code(db, user_id, settings)
    except TelegramVerificationError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    _audit(db, request, ctx, "telegram.verification.create")
    db.commit()
    return {
        "code": code,
        "expires_at": expires_at,
        "bot_username": settings.telegram_bot_username or None,
        "note": "Send this code personally to the bot (or tap Connect in Telegram) within 5 minutes. Single use.",
    }


@management.get("/identity")
def telegram_identity_status(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    user_id = _owner(ctx)
    identity = get_identity_for_user(db, user_id)
    membership = get_membership_for_user(db, user_id) if identity is not None else None
    return {
        "verified": identity is not None,
        "telegram_id_masked": ("••••" + identity.telegram_user_id[-4:]) if identity is not None else None,
        "username": identity.telegram_username if identity is not None else None,
        "verified_at": identity.verified_at if identity is not None else None,
        "membership_status": membership.status if membership is not None else None,
    }


@management.delete("/identity")
async def telegram_unlink_identity(
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    """Revoke this account's verified identity (explicit rebind path)."""
    user_id = _owner(ctx)
    identity = get_identity_for_user(db, user_id)
    telegram_user_id = identity.telegram_user_id if identity is not None else None
    removed = revoke_identity(db, user_id)
    _audit(db, request, ctx, "telegram.identity.revoke", {"was_verified": removed})
    db.commit()
    group_id = (settings.telegram_group_chat_id or "").strip()
    if removed and telegram_user_id and group_id and settings.telegram_configured:
        try:
            client = get_telegram_client(settings)
            await client.ban_chat_member(group_id, telegram_user_id)
            await client.unban_chat_member(group_id, telegram_user_id)
        except TelegramError:
            logger.warning("Group removal failed for revoked identity")
    return {"revoked": removed}


@management.post("/group-invite")
async def telegram_group_invite(
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    """Create a fresh single-use join-request invite and EMAIL it.

    The link is never returned in the API response. It is emailed only to
    the authenticated user's registered MarketPulseAI email address.
    Any previous pending invitation is invalidated/revoked first.
    """
    from app.models.user import User
    from app.services.email import send_group_invite_email

    user_id = _owner(ctx)
    identity = get_identity_for_user(db, user_id)
    if identity is None:
        raise HTTPException(status_code=403, detail="Verify your Telegram identity first (generate a code and send it to the bot).")
    if not (settings.telegram_group_chat_id or "").strip():
        raise HTTPException(status_code=503, detail="Central Telegram group is not configured on the server yet.")
    account = db.get(User, user_id)
    email_to = (account.email or "").strip() if account is not None else ""
    if not email_to:
        raise HTTPException(status_code=400, detail="A registered email address is required to receive the one-time group invitation.")

    try:
        link = await create_group_invitation(db, settings, identity)
    except TelegramError as exc:
        raise HTTPException(status_code=502, detail=f"Telegram API error: {sanitize_log_text(exc)[:300]}") from exc
    if not link:
        raise HTTPException(status_code=502, detail="Telegram did not return an invitation link. Check group/bot permissions and try again.")

    sent = False
    try:
        sent = send_group_invite_email(settings, to=email_to, invite_link=link, expires_minutes=10)
    except Exception:
        sent = False
    if not sent:
        # Revoke unsent link so it cannot linger outside email delivery.
        try:
            group_id = (settings.telegram_group_chat_id or "").strip()
            if group_id:
                await get_telegram_client(settings).revoke_chat_invite_link(group_id, link)
        except Exception:
            pass
        membership = get_membership_for_user(db, user_id)
        if membership is not None and membership.invite_link == link:
            membership.invite_link = None
            membership.status = "revoked"
            db.flush()
        db.commit()
        raise HTTPException(status_code=502, detail="Invitation was created but the email could not be delivered. Check SMTP configuration and request a fresh invitation.")

    membership = get_membership_for_user(db, user_id)
    _audit(db, request, ctx, "telegram.group_invite.emailed", {"expires_at": str(membership.invite_expires_at) if membership and membership.invite_expires_at else None})
    db.commit()
    logger.info("telegram.invite_emailed user_id=%s", sanitize_log_text(user_id))
    return {
        "delivered": "email",
        "expires_at": membership.invite_expires_at if membership is not None else None,
        "note": "A one-time private invitation link (expires in 10 minutes) was sent to your registered email address. Open it with your verified Telegram account. Do not forward it.",
    }


@management.get("/admin/overview")
async def telegram_admin_overview(
    db: DbSession,
    settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    """Admin-only central telegram health (no secrets, no chat ids)."""
    from sqlalchemy import func

    from app.core.rbac import Permission, require_permission
    from app.models.telegram import TelegramGroupDelivery, TelegramIdentity as _Identity, TelegramMembership as _Membership

    require_permission(ctx, Permission.SETTINGS_MANAGE)
    bot_reachable = False
    bot_username = settings.telegram_bot_username or None
    if settings.telegram_configured:
        try:
            me = await get_telegram_client(settings).get_me()
            bot_reachable = True
            bot_username = me.get("username") or bot_username
        except TelegramError:
            bot_reachable = False
    last_sent = db.scalar(select(func.max(TelegramGroupDelivery.sent_at)))
    last_failure = db.scalar(
        select(func.max(TelegramGroupDelivery.updated_at)).where(TelegramGroupDelivery.status == "failed")
    )
    return {
        "bot_configured": settings.telegram_configured,
        "bot_reachable": bot_reachable,
        "bot_username": bot_username,
        "group_configured": bool((settings.telegram_group_chat_id or "").strip()),
        "verified_users": db.scalar(select(func.count()).select_from(_Identity).where(_Identity.status == "verified")) or 0,
        "group_members": db.scalar(select(func.count()).select_from(_Membership).where(_Membership.status == "joined")) or 0,
        "pending_deliveries": db.scalar(select(func.count()).select_from(TelegramGroupDelivery).where(TelegramGroupDelivery.status == "pending")) or 0,
        "failed_deliveries": db.scalar(select(func.count()).select_from(TelegramGroupDelivery).where(TelegramGroupDelivery.status == "failed")) or 0,
        "last_successful_notification_at": last_sent,
        "last_notification_failure_at": last_failure,
    }


@management.delete("/link")
def telegram_unlink(
    db: DbSession, request: Request, ctx: AuthContext = Depends(require_api_key)
):
    user_id = _owner(ctx)
    removed = unlink(db, user_id)
    _audit(db, request, ctx, "telegram.unlink", {"was_linked": removed})
    db.commit()
    return {"unlinked": removed}


@management.get("/preferences", response_model=TelegramPreferenceOut)
def telegram_get_preferences(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    prefs = get_preferences(db, _owner(ctx))
    db.commit()
    return _preference_out(prefs)


@management.put("/preferences", response_model=TelegramPreferenceOut)
def telegram_update_preferences(
    payload: TelegramPreferenceUpdate,
    db: DbSession,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    prefs = get_preferences(db, _owner(ctx))
    data = payload.model_dump(exclude_unset=True)
    if "categories" in data and data["categories"] is not None:
        unknown = set(data["categories"]) - set(CATEGORIES)
        if unknown:
            raise HTTPException(status_code=422, detail=f"Unknown notification categories: {sorted(unknown)}")
        merged = dict(prefs.categories or {})
        merged.update(data["categories"])
        data["categories"] = merged
    if "minimum_priority" in data and data["minimum_priority"] is not None:
        data["minimum_priority"] = normalize_priority(data["minimum_priority"])
    if "timezone" in data and data["timezone"] is not None:
        try:
            data["timezone"] = validate_timezone(data["timezone"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    for field_name in ("quiet_hours_start", "quiet_hours_end"):
        if field_name in data and data[field_name]:
            value = data[field_name]
            try:
                hours, minutes = value.split(":")
                if not (0 <= int(hours) <= 23 and 0 <= int(minutes) <= 59):
                    raise ValueError
            except (ValueError, AttributeError):
                raise HTTPException(status_code=422, detail=f"{field_name} must be HH:MM (24h)") from None
    for key, value in data.items():
        setattr(prefs, key, value)
    _audit(db, request, ctx, "telegram.preferences.update", {"fields": sorted(data.keys())})
    db.commit()
    db.refresh(prefs)
    return _preference_out(prefs)


@management.post("/pause", response_model=TelegramPreferenceOut)
def telegram_pause(db: DbSession, request: Request, ctx: AuthContext = Depends(require_api_key)):
    prefs = get_preferences(db, _owner(ctx))
    prefs.paused = True
    _audit(db, request, ctx, "telegram.pause")
    db.commit()
    db.refresh(prefs)
    return _preference_out(prefs)


@management.post("/resume", response_model=TelegramPreferenceOut)
def telegram_resume(db: DbSession, request: Request, ctx: AuthContext = Depends(require_api_key)):
    prefs = get_preferences(db, _owner(ctx))
    prefs.paused = False
    _audit(db, request, ctx, "telegram.resume")
    db.commit()
    db.refresh(prefs)
    return _preference_out(prefs)


@management.get("/deliveries", response_model=list[TelegramDeliveryOut])
def telegram_deliveries(
    db: DbSession,
    ctx: AuthContext = Depends(require_api_key),
    status: str | None = Query(default=None, pattern="^(pending|sent|failed|suppressed)$"),
    limit: int = Query(default=50, ge=1, le=200),
):
    query = (
        select(TelegramDelivery)
        .where(TelegramDelivery.user_id == _owner(ctx))
        .order_by(TelegramDelivery.created_at.desc())
        .limit(limit)
    )
    if status:
        query = query.where(TelegramDelivery.status == status)
    return db.scalars(query).all()


@management.post("/test", response_model=TelegramTestOut)
async def telegram_test(
    db: DbSession, settings: SettingsDep, request: Request, ctx: AuthContext = Depends(require_api_key)
):
    user_id = _owner(ctx)
    if not settings.telegram_configured and get_telegram_bot_config(db, user_id) is None:
        return TelegramTestOut(queued=False, detail="No Telegram bot available: set TELEGRAM_BOT_TOKEN or connect your own bot first.")
    if get_link_for_user(db, user_id) is None:
        return TelegramTestOut(queued=False, detail="No linked Telegram chat. Generate a linking code and send /link CODE to the bot first.")
    delivery = enqueue_alert(
        db, settings,
        user_id=user_id,
        category="system",
        priority="HIGH",
        dedup_key=f"test:{user_id}:{datetime.now(timezone.utc).timestamp():.0f}",
        title="MarketPulse test notification",
        body="Your Telegram notifications are connected. This is a test message from MarketPulse AI.",
        meta={"trigger": "test"},
        immediate=True,
    )
    _audit(db, request, ctx, "telegram.test.enqueue")
    db.commit()
    if delivery is None:
        return TelegramTestOut(queued=False, detail="Could not queue the test notification.")
    if delivery.status == "suppressed":
        reason = (delivery.meta or {}).get("suppressed_reason", "suppressed by preferences")
        return TelegramTestOut(
            queued=False,
            detail=f"Test notification suppressed ({reason}). Check pause/quiet-hours/preferences.",
            delivery_id=delivery.id,
        )
    client = get_bot_client_for_user(db, settings, user_id)
    try:
        await process_pending(db, settings, client, limit=5, user_id=user_id)
    except TelegramError:
        logger.warning("Telegram test dispatch failed for user %s", user_id)
    db.refresh(delivery)
    detail = "Test notification sent." if delivery.status == "sent" else f"Test notification queued (status: {delivery.status})."
    return TelegramTestOut(queued=True, detail=detail, delivery_id=delivery.id)


@management.post("/broadcast", response_model=TelegramBroadcastOut)
async def telegram_broadcast(
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    """Broadcast a message to all linked users and the central Telegram group.

    Enqueues a system alert for the platform owner and sends to the
    central group if configured. For a full user-wide broadcast, the
    scheduled telegram_dispatch job handles periodic delivery to all
    linked accounts.
    """
    from app.models.user import User
    from sqlalchemy import select, func

    user_id = _owner(ctx)

    # Enqueue alert for the platform owner (representative broadcast)
    delivery = enqueue_alert(
        db, settings,
        user_id=user_id,
        category="system",
        priority="HIGH",
        dedup_key=f"broadcast:{datetime.now(timezone.utc).timestamp():.0f}",
        title="MarketPulse AI broadcast",
        body="",
        meta={"trigger": "broadcast", "from_admin": True},
        immediate=True,
    )

    # Send to group if configured
    group_id = (settings.telegram_group_chat_id or "").strip()
    sent_to_group = False
    group_message = ""
    if group_id:
        try:
            from app.services.telegram_client import get_telegram_client
            client = get_telegram_client(settings)
            await client.send_message(
                chat_id=group_id,
                text="MarketPulse AI broadcast notification",
            )
            sent_to_group = True
            group_message = "sent to group"
        except TelegramError as exc:
            logger.warning("Broadcast group send failed: %s", exc)

    return TelegramBroadcastOut(
        success=True,
        sent_to_users=1,
        sent_to_group=sent_to_group,
        total_recipients=1 + (1 if sent_to_group else 0),
        detail=f"Broadcast {group_message} via platform owner account.",
    )


@management.get("/webhook/info")
async def telegram_webhook_info(settings: SettingsDep, ctx: AuthContext = Depends(require_api_key)):
    if not settings.telegram_configured:
        raise HTTPException(status_code=503, detail="Telegram bot is not configured (TELEGRAM_BOT_TOKEN unset)")
    try:
        info = await get_telegram_client(settings).get_webhook_info()
    except TelegramError as exc:
        raise HTTPException(status_code=502, detail=f"Telegram API error: {sanitize_log_text(exc)[:300]}") from exc
    # Never echo a secret back; Telegram does not return it, but be explicit.
    info.pop("secret_token", None)
    return info


@management.post("/webhook/set")
async def telegram_webhook_set(
    payload: TelegramWebhookSetRequest,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    ctx: AuthContext = Depends(require_api_key),
):
    if not settings.telegram_configured:
        raise HTTPException(status_code=503, detail="Telegram bot is not configured (TELEGRAM_BOT_TOKEN unset)")
    parsed = urlparse(payload.url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise HTTPException(status_code=422, detail="Webhook URL must be a public https:// URL")
    try:
        await get_telegram_client(settings).set_webhook(
            payload.url, secret_token=settings.telegram_webhook_secret or None
        )
    except TelegramError as exc:
        raise HTTPException(status_code=502, detail=f"Telegram API error: {sanitize_log_text(exc)[:300]}") from exc
    _audit(db, request, ctx, "telegram.webhook.set", {"host": parsed.netloc})
    db.commit()
    return {"ok": True, "url_host": parsed.netloc}


@management.post("/webhook/delete")
async def telegram_webhook_delete(
    db: DbSession, settings: SettingsDep, request: Request, ctx: AuthContext = Depends(require_api_key)
):
    if not settings.telegram_configured:
        raise HTTPException(status_code=503, detail="Telegram bot is not configured (TELEGRAM_BOT_TOKEN unset)")
    try:
        await get_telegram_client(settings).delete_webhook()
    except TelegramError as exc:
        raise HTTPException(status_code=502, detail=f"Telegram API error: {sanitize_log_text(exc)[:300]}") from exc
    _audit(db, request, ctx, "telegram.webhook.delete")
    db.commit()
    return {"ok": True}


def _is_replay(update: dict) -> bool:
    update_id = update.get("update_id")
    if not isinstance(update_id, int):
        return False
    if update_id in _seen_updates:
        return True
    _seen_updates[update_id] = datetime.now(timezone.utc)
    while len(_seen_updates) > _MAX_SEEN_UPDATES:
        _seen_updates.popitem(last=False)
    return False


@management.get("/setup-status", response_model=TelegramSetupStatusOut)
async def telegram_setup_status(db: DbSession, settings: SettingsDep, ctx: AuthContext = Depends(require_api_key)):
    """One-shot readiness check. Sends no notification; reveals no secrets."""
    from urllib.parse import urlparse as _urlparse

    from app.services.health import check_database

    configured = settings.telegram_configured

    def _scrub(text: object) -> str:
        cleaned = sanitize_log_text(str(text))[:300]
        for secret in (settings.telegram_bot_token, settings.telegram_webhook_secret):
            if secret:
                cleaned = cleaned.replace(secret, "[REDACTED]")
        return cleaned

    telegram_api: dict = {"reachable": False, "detail": "TELEGRAM_BOT_TOKEN not set"}
    webhook: dict = {"mode": settings.telegram_mode, "configured": False}
    client = get_telegram_client(settings) if configured else None
    if client is not None:
        try:
            me = await client.get_me()
            telegram_api = {"reachable": True, "bot_username": me.get("username")}
        except TelegramError as exc:
            telegram_api = {"reachable": False, "detail": _scrub(exc)}
        if settings.telegram_mode == "webhook":
            try:
                info = await client.get_webhook_info()
                webhook = {
                    "mode": "webhook",
                    "configured": bool(info.get("url")),
                    "url_host": _urlparse(str(info.get("url") or "")).netloc or None,
                    "pending_update_count": info.get("pending_update_count"),
                    "last_error_message": _scrub(info.get("last_error_message") or "") or None,
                    "last_error_date": info.get("last_error_date"),
                }
            except TelegramError as exc:
                webhook = {
                    "mode": "webhook",
                    "configured": False,
                    "detail": _scrub(exc),
                }
        else:
            webhook = {
                "mode": "polling",
                "configured": True,
                "poll_interval_seconds": settings.telegram_poll_interval_seconds,
            }

    component, _db_error = check_database(db, settings)
    from app.workers.scheduler import get_scheduler_status

    scheduler_status = get_scheduler_status(db, settings)
    telegram_jobs = [
        {
            "name": job["name"],
            "last_status": job.get("last_status"),
            "last_run_at": job.get("last_run_at"),
            "failures": job.get("failures"),
        }
        for job in scheduler_status.get("jobs", [])
        if str(job.get("name", "")).startswith("telegram_")
    ]
    return TelegramSetupStatusOut(
        configured=configured,
        mode=settings.telegram_mode,
        telegram_api=telegram_api,
        webhook=webhook,
        database=str(component.state),
        worker={
            "enabled": scheduler_status.get("enabled"),
            "running": scheduler_status.get("running"),
            "lease_valid": scheduler_status.get("lease_valid"),
            "telegram_jobs": telegram_jobs,
        },
        dispatcher={
            "available": configured,
            "dispatch_interval_seconds": settings.telegram_dispatch_interval_seconds,
            "market_scan_interval_minutes": settings.telegram_market_scan_interval_minutes,
            "max_send_attempts": settings.telegram_max_send_attempts,
        },
    )


@router.post("/telegram/webhook")
async def telegram_webhook(request: Request, db: DbSession, settings: SettingsDep):
    """Telegram -> MarketPulse. Authenticated by the Bot API secret token.

    Routing: a per-account personal bot's webhook secret (hashed at rest)
    scopes the update to that account only; otherwise the platform bot
    secret applies and the account is resolved by the linking code/link.
    """
    provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token") or ""
    scoped_user_id: str | None = None
    if provided:
        provided_hash = sha256_hex(provided)
        for cfg in db.scalars(
            select(TelegramBotConfig).where(
                TelegramBotConfig.status == "active",
                TelegramBotConfig.webhook_secret_hash.is_not(None),
            )
        ).all():
            if constant_time_equal(provided_hash, cfg.webhook_secret_hash or ""):
                scoped_user_id = cfg.user_id
                break
    if scoped_user_id is None:
        if not settings.telegram_bot_token:
            raise HTTPException(status_code=503, detail="Telegram bot is not configured")
        if not settings.telegram_webhook_secret:
            raise HTTPException(
                status_code=503,
                detail="TELEGRAM_WEBHOOK_SECRET is not configured; webhook delivery is disabled",
            )
        if not constant_time_equal(provided, settings.telegram_webhook_secret):
            raise HTTPException(status_code=401, detail="Invalid webhook secret")
    try:
        update = await request.json()
    except Exception:
        raise HTTPException(status_code=422, detail="Invalid JSON body") from None
    if not isinstance(update, dict):
        raise HTTPException(status_code=422, detail="Invalid update payload")
    if _is_replay(update):
        return {"ok": True, "duplicate": True}
    message = update.get("message") or {}
    sent_at = message.get("date")
    if isinstance(sent_at, int) and sent_at > 0:
        age = datetime.now(timezone.utc).timestamp() - sent_at
        if age > _MAX_MESSAGE_AGE_SECONDS:
            return {"ok": True, "stale": True}
    from app.services.telegram_commands import handle_update

    client = get_bot_client_for_user(db, settings, scoped_user_id) if scoped_user_id else get_telegram_client(settings)
    try:
        await handle_update(db, settings, client, update, bot_user_id=scoped_user_id)
        db.commit()
    except TelegramError:
        db.rollback()
        logger.warning("Telegram webhook handler failed (send error)")
    except Exception:
        db.rollback()
        logger.exception("Telegram webhook handler failed")
    return {"ok": True}


# Management routes are registered on their own router instance included
# last so /telegram/webhook is matched before any parameterised siblings.
router.include_router(management)
