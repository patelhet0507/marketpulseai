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
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.core.config import Settings
from app.core.logging import sanitize_log_text
from app.core.security import BOOTSTRAP_OWNER_ID, AuthContext, constant_time_equal, require_api_key
from app.models.telegram import TelegramDelivery
from app.schemas.telegram import (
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
from app.services.telegram import (
    CATEGORIES,
    create_link_code,
    get_link_for_user,
    get_preferences,
    normalize_priority,
    unlink,
    validate_timezone,
)
from app.services.telegram_client import TelegramError, get_telegram_client
from app.services.telegram_dispatch import enqueue_alert, process_pending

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
    db.commit()
    if not settings.telegram_configured:
        note = "Telegram bot is not configured on the server (TELEGRAM_BOT_TOKEN is unset)."
    elif link is None:
        note = "One common bot for all accounts: generate a code and tap Connect in Telegram, or send /link CODE to the bot."
    else:
        note = "Linked to the common bot. Manage categories, quiet hours and thresholds below."
    return TelegramStatusOut(
        configured=settings.telegram_configured,
        mode=settings.telegram_mode,
        shared_bot=True,
        bot_username=settings.telegram_bot_username or None,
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
    if not settings.telegram_configured:
        return TelegramTestOut(queued=False, detail="Telegram bot is not configured (TELEGRAM_BOT_TOKEN unset).")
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
    client = get_telegram_client(settings)
    try:
        await process_pending(db, settings, client, limit=5, user_id=user_id)
    except TelegramError:
        logger.warning("Telegram test dispatch failed for user %s", user_id)
    db.refresh(delivery)
    detail = "Test notification sent." if delivery.status == "sent" else f"Test notification queued (status: {delivery.status})."
    return TelegramTestOut(queued=True, detail=detail, delivery_id=delivery.id)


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
    """Telegram -> MarketPulse. Authenticated by the Bot API secret token."""
    if not settings.telegram_bot_token:
        raise HTTPException(status_code=503, detail="Telegram bot is not configured")
    if not settings.telegram_webhook_secret:
        raise HTTPException(
            status_code=503,
            detail="TELEGRAM_WEBHOOK_SECRET is not configured; webhook delivery is disabled",
        )
    provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token") or ""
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

    client = get_telegram_client(settings)
    try:
        await handle_update(db, settings, client, update)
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
