"""Per-user watchlists, notifications, preferences, saved research and audit trail."""

from __future__ import annotations

from datetime import timezone
import hashlib

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import delete, func, select

from app.api.deps import DbSession, PaginationDep, SettingsDep
from app.core.rbac import Permission, require_permission
from app.core.security import AuthContext, require_api_key
from app.db.base import utcnow
from app.models.ai import Prediction
from app.models.events import EventEntity, NewsEvent
from app.models.market import Exchange, Instrument, PriceBar
from app.models.user import (
    BOOTSTRAP_OWNER_ID,
    AuditLog,
    Notification,
    SavedResearch,
    UserSettings,
    Watchlist,
    WatchlistItem,
)
from app.schemas.common import Page
from app.schemas.user import (
    AuditLogOut,
    NotificationOut,
    NotificationThresholds,
    PushDeviceOut,
    PushTokenRegister,
    SavedResearchCreate,
    SavedResearchOut,
    SettingOut,
    SettingUpdate,
    WatchlistCreate,
    WatchlistItemCreate,
    WatchlistItemOut,
    WatchlistItemUpdate,
    WatchlistOut,
    WatchlistUpdate,
)
from app.services.audit import audit_request, record_audit
from app.services.notifications import get_thresholds

router = APIRouter(tags=["user"], dependencies=[Depends(require_api_key)])


def _owner(ctx: AuthContext) -> str:
    """Resolve the owning account for per-user data.

    Real user principals always carry their own id. The bootstrap owner is
    only the fallback for the legacy single-key ("app") and anonymous-dev
    principals, which are owner-scoped by design. Any other principal
    without a user id (e.g. a personal key not tied to a user) must NOT
    silently inherit the owner's settings/watchlists/notifications.
    """
    if ctx.user_id:
        return ctx.user_id
    if ctx.kind in ("app", "anonymous-dev"):
        return BOOTSTRAP_OWNER_ID
    raise HTTPException(
        status_code=403,
        detail="This resource requires a user account; it is not shared across accounts",
    )


def _request_ip(request: Request, settings) -> str | None:
    return (
        request.headers.get("x-forwarded-for").split(",")[0].strip()
        if settings.trust_proxy_headers and request.headers.get("x-forwarded-for")
        else request.client.host if request.client else None
    )


def _audit(db: DbSession, request: Request, settings, ctx: AuthContext, action: str, **kwargs) -> None:
    audit_request(
        db, request, actor=ctx.actor, action=action, actor_user_id=_owner(ctx),
        trust_proxy=settings.trust_proxy_headers, **kwargs,
    )


# ---------------------------------------------------------------------------
# Watchlists
# ---------------------------------------------------------------------------


def _watchlist_out(db: DbSession, watchlist: Watchlist, settings) -> WatchlistOut:
    from app.services.serializers import fetch_prediction_outs, serialize_events

    items = db.scalars(
        select(WatchlistItem).where(WatchlistItem.watchlist_id == watchlist.id)
        .order_by(WatchlistItem.created_at)
    ).all()
    instrument_ids = [item.instrument_id for item in items]
    instruments = {
        instrument.id: (instrument, exchange_code, exchange_country)
        for instrument, exchange_code, exchange_country in db.execute(
            select(Instrument, Exchange.code, Exchange.country)
            .join(Exchange, Exchange.id == Instrument.exchange_id)
            .where(Instrument.id.in_(instrument_ids))
        ).all()
    } if instrument_ids else {}
    item_outs = []
    for item in items:
        instrument_data = instruments.get(item.instrument_id)
        instrument, exchange_code, exchange_country = instrument_data if instrument_data else (None, None, None)
        latest = db.scalar(
            select(PriceBar).where(
                PriceBar.instrument_id == item.instrument_id,
                PriceBar.interval == "1d",
                PriceBar.validation_status == "VALID",
            ).order_by(PriceBar.timestamp.desc()).limit(1)
        )
        price_at = latest.timestamp if latest else None
        if price_at and price_at.tzinfo is None:
            price_at = price_at.replace(tzinfo=timezone.utc)
        age_hours = max(0.0, (utcnow() - price_at).total_seconds() / 3600) if price_at else None

        event_rows = db.scalars(
            select(NewsEvent).join(EventEntity, EventEntity.event_id == NewsEvent.id)
            .where(EventEntity.instrument_id == item.instrument_id)
            .order_by(NewsEvent.published_at.desc()).distinct().limit(3)
        ).all()
        event_outs = serialize_events(db, list(event_rows))
        prediction_outs = fetch_prediction_outs(db, instrument_id=item.instrument_id, limit=3)
        item_outs.append(WatchlistItemOut(
            id=item.id,
            watchlist_id=item.watchlist_id,
            instrument_id=item.instrument_id,
            note=item.note,
            pinned=item.pinned,
            ticker=instrument.ticker if instrument else None,
            company_name=instrument.name if instrument else None,
            exchange=exchange_code,
            country=(instrument.country or exchange_country) if instrument else exchange_country,
            sector=instrument.sector if instrument else None,
            latest_price=latest.close if latest else None,
            price_currency=latest.currency if latest else None,
            price_at=price_at,
            price_age_hours=round(age_hours, 2) if age_hours is not None else None,
            price_is_stale=bool(age_hours > settings.price_stale_after_days * 24) if age_hours is not None else None,
            price_source=latest.source if latest else None,
            price_is_synthetic=latest.is_synthetic if latest else False,
            recent_events=[row.model_dump(mode="json") for row in event_outs],
            recent_predictions=[row.model_dump(mode="json") for row in prediction_outs],
        ))
    return WatchlistOut(
        id=watchlist.id,
        name=watchlist.name,
        description=watchlist.description,
        is_default=watchlist.is_default,
        is_scalper=watchlist.is_scalper,
        items=item_outs,
        created_at=watchlist.created_at,
    )


def _owned_watchlist(db: DbSession, watchlist_id: str, owner: str) -> Watchlist:
    watchlist = db.scalar(
        select(Watchlist).where(Watchlist.id == watchlist_id, Watchlist.user_id == owner)
    )
    if watchlist is None:
        # Identical 404 for missing or someone else's object (no IDOR disclosure).
        raise HTTPException(status_code=404, detail="Watchlist not found")
    return watchlist


@router.get("/watchlists", response_model=list[WatchlistOut])
def list_watchlists(db: DbSession, settings: SettingsDep, ctx: AuthContext = Depends(require_api_key)):
    owner = _owner(ctx)
    rows = db.scalars(
        select(Watchlist).where(Watchlist.user_id == owner).order_by(Watchlist.created_at)
    ).all()
    return [_watchlist_out(db, row, settings) for row in rows]


@router.post("/watchlists", response_model=WatchlistOut, status_code=201)
def create_watchlist(
    payload: WatchlistCreate, db: DbSession, request: Request, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    owner = _owner(ctx)
    if payload.is_default:
        for row in db.scalars(select(Watchlist).where(Watchlist.user_id == owner, Watchlist.is_default.is_(True))).all():
            row.is_default = False
    watchlist = Watchlist(**payload.model_dump(), user_id=owner)
    db.add(watchlist)
    _audit(db, request, settings, ctx, "watchlist.create",
           entity_type="watchlist", entity_id=watchlist.id, detail={"name": payload.name})
    db.commit()
    db.refresh(watchlist)
    return _watchlist_out(db, watchlist, settings)


@router.patch("/watchlists/{watchlist_id}", response_model=WatchlistOut)
def update_watchlist(
    watchlist_id: str, payload: WatchlistUpdate, db: DbSession, request: Request, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    owner = _owner(ctx)
    watchlist = _owned_watchlist(db, watchlist_id, owner)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("is_default"):
        for row in db.scalars(select(Watchlist).where(Watchlist.user_id == owner, Watchlist.is_default.is_(True))).all():
            row.is_default = False
    for key, value in changes.items():
        setattr(watchlist, key, value)
    _audit(db, request, settings, ctx, "watchlist.update",
           entity_type="watchlist", entity_id=watchlist.id, detail={"fields": sorted(changes)})
    db.commit()
    db.refresh(watchlist)
    return _watchlist_out(db, watchlist, settings)


@router.delete("/watchlists/{watchlist_id}", status_code=204)
def delete_watchlist(
    watchlist_id: str, db: DbSession, request: Request, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    watchlist = _owned_watchlist(db, watchlist_id, _owner(ctx))
    db.execute(delete(WatchlistItem).where(WatchlistItem.watchlist_id == watchlist_id))
    db.delete(watchlist)
    _audit(db, request, settings, ctx, "watchlist.delete",
           entity_type="watchlist", entity_id=watchlist.id)
    db.commit()


@router.post("/watchlists/{watchlist_id}/items", response_model=WatchlistItemOut, status_code=201)
def add_watchlist_item(
    watchlist_id: str, payload: WatchlistItemCreate, db: DbSession, request: Request, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    watchlist = _owned_watchlist(db, watchlist_id, _owner(ctx))
    instrument = db.get(Instrument, payload.instrument_id)
    if instrument is None:
        raise HTTPException(status_code=404, detail="Instrument not found")
    existing = db.scalar(
        select(WatchlistItem).where(
            WatchlistItem.watchlist_id == watchlist_id,
            WatchlistItem.instrument_id == payload.instrument_id,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Instrument already in watchlist")
    item = WatchlistItem(
        watchlist_id=watchlist_id, instrument_id=payload.instrument_id,
        note=payload.note, pinned=payload.pinned,
    )
    db.add(item)
    _audit(db, request, settings, ctx, "watchlist.item.add",
           entity_type="watchlist_item", entity_id=watchlist.id,
           detail={"instrument_id": payload.instrument_id})
    db.commit()
    db.refresh(item)
    return WatchlistItemOut(
        id=item.id,
        watchlist_id=item.watchlist_id,
        instrument_id=item.instrument_id,
        note=item.note,
        pinned=item.pinned,
        ticker=instrument.ticker,
        company_name=instrument.name,
    )


@router.patch("/watchlists/{watchlist_id}/items/{item_id}", response_model=WatchlistItemOut)
def update_watchlist_item(
    watchlist_id: str, item_id: str, payload: WatchlistItemUpdate,
    db: DbSession, ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    _owned_watchlist(db, watchlist_id, _owner(ctx))
    item = db.get(WatchlistItem, item_id)
    if item is None or item.watchlist_id != watchlist_id:
        raise HTTPException(status_code=404, detail="Watchlist item not found")
    changes = payload.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(item, key, value)
    db.commit()
    db.refresh(item)
    instrument = db.get(Instrument, item.instrument_id)
    return WatchlistItemOut(
        id=item.id,
        watchlist_id=item.watchlist_id,
        instrument_id=item.instrument_id,
        note=item.note,
        pinned=item.pinned,
        ticker=instrument.ticker if instrument else None,
        company_name=instrument.name if instrument else None,
    )


@router.delete("/watchlists/{watchlist_id}/items/{item_id}", status_code=204)
def remove_watchlist_item(
    watchlist_id: str, item_id: str, db: DbSession, request: Request, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.WATCHLISTS_MANAGE)
    _owned_watchlist(db, watchlist_id, _owner(ctx))
    item = db.get(WatchlistItem, item_id)
    if item is None or item.watchlist_id != watchlist_id:
        raise HTTPException(status_code=404, detail="Watchlist item not found")
    db.delete(item)
    _audit(db, request, settings, ctx, "watchlist.item.remove",
           entity_type="watchlist_item", entity_id=watchlist_id)
    db.commit()


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


@router.get("/notifications", response_model=Page[NotificationOut])
def list_notifications(
    db: DbSession, pagination: PaginationDep, ctx: AuthContext = Depends(require_api_key),
    unread_only: bool = False, priority: str | None = None, status: str | None = None,
):
    filters = [Notification.user_id == _owner(ctx)]
    if unread_only:
        filters.append(Notification.read_at.is_(None))
    if priority:
        filters.append(Notification.priority == priority.upper())
    if status:
        filters.append(Notification.status == status)
    total = db.scalar(select(func.count()).select_from(Notification).where(*filters)) or 0
    rows = db.scalars(
        select(Notification)
        .where(*filters)
        .order_by(Notification.created_at.desc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    ).all()
    return Page(
        items=[NotificationOut.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
def mark_notification_read(notification_id: str, db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    row = db.scalar(
        select(Notification).where(Notification.id == notification_id, Notification.user_id == _owner(ctx))
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    if row.read_at is None:
        row.read_at = utcnow()
        db.commit()
    return row


@router.post("/notifications/read-all")
def mark_all_read(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    rows = db.scalars(
        select(Notification).where(Notification.user_id == _owner(ctx), Notification.read_at.is_(None))
    ).all()
    for row in rows:
        row.read_at = utcnow()
    db.commit()
    return {"updated": len(rows)}


@router.get("/notifications/preferences", response_model=NotificationThresholds)
def get_notification_preferences(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    return get_thresholds(db, _owner(ctx))


@router.put("/notifications/preferences", response_model=NotificationThresholds)
def update_notification_preferences(
    payload: NotificationThresholds, db: DbSession, request: Request, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    owner = _owner(ctx)
    row = db.scalar(select(UserSettings).where(UserSettings.user_id == owner, UserSettings.key == "notifications"))
    if row is None:
        row = UserSettings(user_id=owner, key="notifications", value=payload.model_dump())
        db.add(row)
    else:
        row.value = payload.model_dump()
    _audit(db, request, settings, ctx, "notifications.preferences.update",
           entity_type="user_settings", entity_id=row.id, detail=payload.model_dump())
    db.commit()
    return payload


@router.post("/notifications/dispatch-pending")
def dispatch_pending(db: DbSession, settings: SettingsDep, ctx: AuthContext = Depends(require_api_key)):
    require_permission(ctx, Permission.SETTINGS_MANAGE)
    from app.services.notifications import NotificationService

    service = NotificationService(db, settings)
    rows = db.scalars(
        select(Notification).where(Notification.status == "pending", Notification.channel == "push")
    ).all()
    sent = sum(1 for row in rows if service.dispatch_push(row, user_id=row.user_id))
    db.commit()
    return {"attempted": len(rows), "sent": sent}


# ---------------------------------------------------------------------------
# User settings
# ---------------------------------------------------------------------------

ALLOWED_SETTING_KEYS = {"notifications", "push_tokens", "ui", "research"}


@router.get("/settings", response_model=list[SettingOut])
def list_settings(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    rows = db.scalars(
        select(UserSettings).where(UserSettings.user_id == _owner(ctx)).order_by(UserSettings.key)
    ).all()
    return [SettingOut(key=row.key, value=row.value) for row in rows]


@router.get("/settings/public")
def public_settings(settings: SettingsDep):
    return {
        "app_name": settings.app_name,
        "environment": settings.environment,
        "demo_mode": settings.demo_mode,
        "auth_required": settings.auth_required,
        "registration_enabled": settings.registration_enabled,
        "password_reset_enabled": settings.password_reset_enabled,
        "cookie_auth_enabled": settings.cookie_auth_enabled,
        "push_server_enabled": bool(settings.fcm_enabled and settings.fcm_service_account_json),
        "push_status": "CONFIGURED" if settings.fcm_enabled and settings.fcm_service_account_json else "PUSH_NOT_CONFIGURED",
        "providers": settings.provider_flags(),
        "rate_limit_per_minute": settings.rate_limit_per_minute,
    }


@router.put("/settings/{key}", response_model=SettingOut)
def upsert_setting(
    key: str, payload: SettingUpdate, db: DbSession, request: Request, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.SETTINGS_MANAGE_OWN)
    owner = _owner(ctx)
    if key not in ALLOWED_SETTING_KEYS:
        raise HTTPException(
            status_code=400,
            detail=f"Setting key not allowed. Allowed: {sorted(ALLOWED_SETTING_KEYS)}",
        )
    row = db.scalar(select(UserSettings).where(UserSettings.user_id == owner, UserSettings.key == key))
    if row is None:
        row = UserSettings(user_id=owner, key=key, value=payload.value)
        db.add(row)
    else:
        row.value = payload.value
    _audit(db, request, settings, ctx, "settings.update",
           entity_type="user_settings", entity_id=row.id, detail={"key": key})
    db.commit()
    return SettingOut(key=row.key, value=row.value)


def _push_device_id(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:32]


def _push_tokens(db: DbSession, owner: str) -> tuple[UserSettings | None, list[dict]]:
    row = db.scalar(select(UserSettings).where(UserSettings.user_id == owner, UserSettings.key == "push_tokens"))
    return row, list((row.value or {}).get("tokens", [])) if row else []


@router.get("/settings/push-devices", response_model=list[PushDeviceOut])
def list_push_devices(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    _, tokens = _push_tokens(db, _owner(ctx))
    return [PushDeviceOut(
        id=item.get("id") or _push_device_id(item.get("token", "")),
        platform=item.get("platform", "unknown"),
        device_label=item.get("device_label"),
        registered_at=item.get("registered_at"),
    ) for item in tokens if item.get("token")]


@router.post("/settings/push-tokens")
def register_push_token(
    payload: PushTokenRegister, db: DbSession, ctx: AuthContext = Depends(require_api_key),
):
    owner = _owner(ctx)
    row, tokens = _push_tokens(db, owner)
    device_id = _push_device_id(payload.token)
    tokens = [item for item in tokens if item.get("id") != device_id and item.get("token") != payload.token]
    tokens.append({
        "id": device_id,
        "token": payload.token,
        "platform": payload.platform,
        "device_label": payload.device_label,
        "registered_at": utcnow().isoformat(),
    })
    data = {"tokens": tokens[-20:]}
    if row is None:
        db.add(UserSettings(user_id=owner, key="push_tokens", value=data))
    else:
        row.value = data
    db.commit()
    return {"registered": True, "device_id": device_id, "device_count": len(data["tokens"])}


@router.delete("/settings/push-devices/{device_id}")
def revoke_push_device(
    device_id: str, db: DbSession, ctx: AuthContext = Depends(require_api_key),
):
    owner = _owner(ctx)
    row, tokens = _push_tokens(db, owner)
    if row is None:
        return {"removed": False}
    remaining = [
        item for item in tokens
        if (item.get("id") or _push_device_id(item.get("token", ""))) != device_id
    ]
    removed = len(remaining) != len(tokens)
    row.value = {**(row.value or {}), "tokens": remaining}
    db.commit()
    return {"removed": removed, "device_count": len(remaining)}


@router.delete("/settings/push-tokens", include_in_schema=False)
def unregister_push_token_compat(
    db: DbSession, ctx: AuthContext = Depends(require_api_key), token: str = Query(min_length=10),
):
    """Backward-compatible revoke endpoint; prefer the device-id path API."""
    owner = _owner(ctx)
    row, tokens = _push_tokens(db, owner)
    if row is None:
        return {"removed": False}
    remaining = [item for item in tokens if item.get("token") != token]
    row.value = {**(row.value or {}), "tokens": remaining}
    db.commit()
    return {"removed": len(remaining) != len(tokens), "token_count": len(remaining)}


# ---------------------------------------------------------------------------
# Saved research (private per user)
# ---------------------------------------------------------------------------


@router.get("/research/saved", response_model=list[SavedResearchOut])
def list_saved_research(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    rows = db.scalars(
        select(SavedResearch).where(SavedResearch.user_id == _owner(ctx))
        .order_by(SavedResearch.created_at.desc())
    ).all()
    return [SavedResearchOut.model_validate(row) for row in rows]


@router.post("/research/saved", response_model=SavedResearchOut, status_code=201)
def save_research(
    payload: SavedResearchCreate, db: DbSession, request: Request, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.SAVED_RESEARCH_MANAGE)
    owner = _owner(ctx)
    existing = db.scalar(
        select(SavedResearch).where(
            SavedResearch.user_id == owner,
            SavedResearch.resource_type == payload.resource_type,
            SavedResearch.resource_id == payload.resource_id,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Research item already saved")
    row = SavedResearch(**payload.model_dump(), user_id=owner)
    db.add(row)
    _audit(db, request, settings, ctx, "saved_research.create",
           entity_type="saved_research", entity_id=row.id,
           detail={"resource_type": row.resource_type, "resource_id": row.resource_id})
    db.commit()
    return SavedResearchOut.model_validate(row)


@router.delete("/research/saved/{saved_id}", status_code=204)
def delete_saved_research(
    saved_id: str, db: DbSession, request: Request, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.SAVED_RESEARCH_MANAGE)
    row = db.scalar(select(SavedResearch).where(SavedResearch.id == saved_id, SavedResearch.user_id == _owner(ctx)))
    if row is None:
        raise HTTPException(status_code=404, detail="Saved research not found")
    db.delete(row)
    _audit(db, request, settings, ctx, "saved_research.delete",
           entity_type="saved_research", entity_id=saved_id)
    db.commit()


# ---------------------------------------------------------------------------
# Audit (protected: OWNER / ADMIN only)
# ---------------------------------------------------------------------------


@router.get("/audit", response_model=Page[AuditLogOut])
def list_audit_logs(
    db: DbSession, pagination: PaginationDep, ctx: AuthContext = Depends(require_api_key),
    action: str | None = None,
):
    require_permission(ctx, Permission.AUDIT_READ)
    filters = [AuditLog.action == action] if action else []
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*filters)) or 0
    rows = db.scalars(
        select(AuditLog)
        .where(*filters)
        .order_by(AuditLog.created_at.desc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    ).all()
    return Page(
        items=[AuditLogOut.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )
