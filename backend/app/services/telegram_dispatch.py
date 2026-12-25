"""Telegram delivery queue: enqueue rules, sending, market scan, briefings.

Producers never call Telegram directly. They enqueue ``TelegramDelivery``
rows (idempotent per user+dedup key); the scheduler's dispatch job sends due
rows respecting quiet hours, pause state, per-user priority floors,
cooldowns, batching delays and Telegram 429 back-off. News/research/health
alerts reuse the existing ``NotificationService`` triggers via
:func:`enqueue_for_notification`, so Telegram inherits its thresholds and
deduplication instead of inventing a parallel rules engine.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import sanitize_log_text
from app.db.base import utcnow
from app.models.market import Exchange, Instrument, PriceBar
from app.models.telegram import TelegramDelivery, TelegramGroupDelivery, TelegramIdentity, TelegramLink, TelegramPreference
from app.models.user import Notification, Watchlist, WatchlistItem
from app.services.notifications import in_quiet_hours
from app.services.telegram import (
    esc,
    format_timestamp,
    get_link_for_user,
    get_preferences,
    normalize_priority,
    priority_rank,
    split_message,
)
from app.services.telegram_client import TelegramError, TelegramRateLimited

logger = logging.getLogger(__name__)

FOOTER = "Research information only - not a trade instruction."


def _tz(name: str | None):
    try:
        return ZoneInfo(name or "Asia/Kolkata")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _parse_hhmm(value: str | None) -> time | None:
    if not value:
        return None
    try:
        hours, minutes = value.split(":")
        return time(int(hours), int(minutes))
    except (ValueError, AttributeError):
        return None


def _next_quiet_end(now_local: datetime, end: str | None) -> datetime:
    end_t = _parse_hhmm(end) or time(7, 0)
    candidate = datetime.combine(now_local.date(), end_t, tzinfo=now_local.tzinfo)
    if candidate <= now_local:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def _next_digest_time(now_utc: datetime, prefs: TelegramPreference, settings: Settings) -> datetime:
    tz = _tz(prefs.timezone)
    local = now_utc.astimezone(tz)
    digest_t = _parse_hhmm(settings.telegram_digest_time) or time(8, 0)
    candidate = datetime.combine(local.date(), digest_t, tzinfo=tz)
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def _cooldown_hit(db: Session, user_id: str, category: str, instrument_id: str | None, cutoff: datetime) -> bool:
    if not instrument_id:
        return False
    rows = db.scalars(
        select(TelegramDelivery)
        .where(
            TelegramDelivery.user_id == user_id,
            TelegramDelivery.category == category,
            TelegramDelivery.created_at >= cutoff,
            TelegramDelivery.status.in_(("pending", "sent")),
        )
        .limit(50)
    ).all()
    return any((row.meta or {}).get("instrument_id") == instrument_id for row in rows)


def enqueue_alert(
    db: Session,
    settings: Settings,
    *,
    user_id: str,
    category: str,
    priority: str,
    dedup_key: str,
    title: str,
    body: str,
    meta: dict | None = None,
    immediate: bool = False,
) -> TelegramDelivery | None:
    """Queue one alert for a linked user, or record why it was suppressed."""
    link = get_link_for_user(db, user_id)
    if link is None:
        return None
    existing = db.scalar(
        select(TelegramDelivery).where(
            TelegramDelivery.user_id == user_id,
            TelegramDelivery.dedup_key == dedup_key,
        )
    )
    if existing is not None:
        return existing  # idempotent re-enqueue

    prefs = get_preferences(db, user_id)
    priority = normalize_priority(priority)
    now = utcnow()
    meta = dict(meta or {})
    status = "pending"
    reason: str | None = None
    scheduled_for = now

    categories = prefs.categories if isinstance(prefs.categories, dict) else {}
    if not prefs.enabled:
        status, reason = "suppressed", "disabled"
    elif prefs.paused:
        status, reason = "suppressed", "paused"
    elif categories.get(category, True) is False:
        status, reason = "suppressed", "category_disabled"
    elif priority_rank(priority) < priority_rank(prefs.minimum_priority) and category != "briefings":
        # Briefings are user-scheduled digest content (LOW = "deliver with the
        # digest"), not unsolicited alerts, so the priority floor must not
        # suppress them; enabled/paused/category/quiet-hours still apply.
        status, reason = "suppressed", "below_minimum_priority"
    elif _cooldown_hit(
        db, user_id, category, meta.get("instrument_id"),
        now - timedelta(minutes=max(0, prefs.cooldown_minutes)),
    ):
        status, reason = "suppressed", "cooldown"

    if status == "pending":
        tz = _tz(prefs.timezone)
        local_now = now.astimezone(tz)
        if priority != "CRITICAL" and in_quiet_hours(local_now, prefs.quiet_hours_start, prefs.quiet_hours_end):
            scheduled_for = _next_quiet_end(local_now, prefs.quiet_hours_end)
            meta["delayed_quiet_hours"] = True
        elif priority == "LOW":
            scheduled_for = _next_digest_time(now, prefs, settings)
            meta["batched_digest"] = True
        elif priority == "NORMAL" and not immediate:
            scheduled_for = now + timedelta(minutes=max(0, settings.telegram_normal_batch_delay_minutes))
            meta["batched"] = True
    if reason:
        meta["suppressed_reason"] = reason

    delivery = TelegramDelivery(
        user_id=user_id,
        link_id=link.id,
        category=category,
        priority=priority,
        dedup_key=dedup_key[:255],
        title=str(sanitize_log_text(title))[:512],
        body=str(sanitize_log_text(body))[:8000],
        status=status,
        attempts=0,
        scheduled_for=scheduled_for,
        meta=meta,
    )
    try:
        with db.begin_nested():
            db.add(delivery)
            db.flush()
    except IntegrityError:
        db.rollback()
        return db.scalar(
            select(TelegramDelivery).where(
                TelegramDelivery.user_id == user_id,
                TelegramDelivery.dedup_key == dedup_key[:255],
            )
        )
    return delivery


_TRIGGER_CATEGORY = {
    "event": "news",
    "new_prediction": "research",
    "prediction_outcome": "research",
    "provider_warning": "health",
    "data_quality_warning": "health",
}

# Privacy classification: only platform-wide / shared-market-intelligence
# notifications may be published to the common group. Account-specific
# content (watchlist-triggered alerts, personal settings/activity) never
# crosses over unless a producer explicitly marks meta.community_safe.
GROUP_SAFE_TRIGGERS = frozenset(_TRIGGER_CATEGORY)

PRIORITY_MARKERS = {
    "CRITICAL": "🚨 CRITICAL",
    "HIGH": "🔶 HIGH",
    "NORMAL": "🔵 MEDIUM",
    "MEDIUM": "🔵 MEDIUM",
    "LOW": "⚪ LOW",
}


def is_group_safe(notification: Notification) -> bool:
    meta = notification.meta or {}
    if meta.get("community_safe") is True:
        return True
    trigger = str(meta.get("trigger") or "event")
    return trigger in GROUP_SAFE_TRIGGERS


def enqueue_group_alert(
    db: Session,
    settings: Settings,
    *,
    dedup_key: str,
    category: str,
    priority: str,
    title: str,
    body: str,
    notification_id: str | None = None,
    meta: dict | None = None,
) -> TelegramGroupDelivery | None:
    """Queue one centralized-group delivery (all priorities, no per-user prefs)."""
    group_id = (settings.telegram_group_chat_id or "").strip()
    if not group_id:
        return None
    dedup = dedup_key[:255]
    existing = db.scalar(select(TelegramGroupDelivery).where(TelegramGroupDelivery.dedup_key == dedup))
    if existing is not None:
        return existing
    row = TelegramGroupDelivery(
        notification_id=notification_id,
        group_chat_id=group_id,
        dedup_key=dedup,
        category=category,
        priority=normalize_priority(priority),
        title=str(sanitize_log_text(title))[:512],
        body=str(sanitize_log_text(body))[:8000],
        status="pending",
        scheduled_for=utcnow(),
        meta=dict(meta or {}),
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        db.rollback()
        return db.scalar(select(TelegramGroupDelivery).where(TelegramGroupDelivery.dedup_key == dedup))
    return row


def format_group_message(row: TelegramGroupDelivery) -> str:
    marker = PRIORITY_MARKERS.get(row.priority, row.priority)
    return f"{esc(marker)} · {esc(row.category)}\n<b>{esc(row.title)}</b>\n\n{esc(row.body)}\n\n<i>{esc(FOOTER)}</i>"


async def process_group_pending(db: Session, settings: Settings, client, *, limit: int = 20) -> dict:
    """Send due centralized-group deliveries via the platform bot."""
    counts = {"sent": 0, "failed": 0, "deferred": 0, "suppressed": 0}
    group_id = (settings.telegram_group_chat_id or "").strip()
    if not group_id or not getattr(client, "configured", False):
        return {**counts, "skipped": "telegram group not configured"}
    now = utcnow()
    rows = db.scalars(
        select(TelegramGroupDelivery)
        .where(TelegramGroupDelivery.status == "pending", TelegramGroupDelivery.scheduled_for <= now)
        .order_by(TelegramGroupDelivery.scheduled_for.asc())
        .limit(limit)
    ).all()
    for row in rows:
        try:
            message_id = None
            for chunk in split_message(format_group_message(row)):
                sent = await client.send_message(group_id, chunk)
                if message_id is None:
                    message_id = str(sent.get("message_id") or "") or None
            row.status = "sent"
            row.sent_at = utcnow()
            row.attempts += 1
            row.last_error = None
            row.provider_message_id = message_id
            counts["sent"] += 1
        except TelegramRateLimited as exc:
            row.attempts += 1
            row.last_error = str(sanitize_log_text(exc))[:500]
            if row.attempts >= settings.telegram_max_send_attempts:
                row.status = "failed"
                counts["failed"] += 1
            else:
                row.scheduled_for = utcnow() + timedelta(seconds=min(max(exc.retry_after or 60.0, 1.0), 600.0))
                counts["deferred"] += 1
        except TelegramError as exc:
            row.attempts += 1
            row.last_error = str(sanitize_log_text(exc))[:500]
            if row.attempts >= settings.telegram_max_send_attempts:
                row.status = "failed"
                counts["failed"] += 1
            else:
                row.scheduled_for = utcnow() + timedelta(seconds=2 ** row.attempts)
                counts["deferred"] += 1
        db.flush()
    db.commit()
    return counts


def enqueue_for_notification(db: Session, settings: Settings, notification: Notification) -> TelegramDelivery | None:
    """Bridge an existing in-app notification into the Telegram queue."""
    if not settings.telegram_configured:
        from app.services.telegram import get_telegram_bot_config

        if get_telegram_bot_config(db, notification.user_id) is None:
            return None
    trigger = str((notification.meta or {}).get("trigger") or "event")
    category = _TRIGGER_CATEGORY.get(trigger, "system")
    delivery = enqueue_alert(
        db,
        settings,
        user_id=notification.user_id,
        category=category,
        priority=notification.priority,
        dedup_key=f"notification:{notification.id}",
        title=notification.title,
        body=notification.body,
        meta={
            "notification_id": notification.id,
            "trigger": trigger,
            "event_id": notification.event_id,
            "prediction_id": notification.prediction_id,
            "instrument_id": (notification.meta or {}).get("instrument_id"),
        },
    )
    # Centralized group: community-safe notifications go to the common
    # group at EVERY priority (no per-user preference filtering). Private
    # account-specific notifications never cross over.
    if is_group_safe(notification):
        enqueue_group_alert(
            db,
            settings,
            dedup_key=f"group:notification:{notification.id}",
            category=category,
            priority=notification.priority,
            title=notification.title,
            body=notification.body,
            notification_id=notification.id,
            meta={"trigger": trigger, "instrument_id": (notification.meta or {}).get("instrument_id")},
        )
    return delivery


async def process_pending(
    db: Session,
    settings: Settings,
    client,
    *,
    limit: int = 20,
    user_id: str | None = None,
) -> dict:
    """Send due pending deliveries; persist every attempt outcome.

    ``client`` may be a single client or a ``factory(user_id) -> client``
    callable (used by the scheduler so each account's deliveries go out
    through that account's own bot token).
    """
    counts = {"sent": 0, "failed": 0, "deferred": 0, "suppressed": 0}
    is_factory = callable(client) and not hasattr(client, "send_message")
    if not is_factory and not settings.telegram_configured and getattr(client, "configured", True) is False:
        return {**counts, "skipped": "telegram not configured"}
    now = utcnow()
    query = (
        select(TelegramDelivery)
        .where(TelegramDelivery.status == "pending", TelegramDelivery.scheduled_for <= now)
        .order_by(TelegramDelivery.scheduled_for.asc())
        .limit(limit)
    )
    if user_id:
        query = query.where(TelegramDelivery.user_id == user_id)
    rows = db.scalars(query).all()
    for row in rows:
        link = db.get(TelegramLink, row.link_id) if row.link_id else get_link_for_user(db, row.user_id)
        if link is None or link.status != "linked":
            row.status = "suppressed"
            row.meta = {**(row.meta or {}), "suppressed_reason": "unlinked"}
            counts["suppressed"] += 1
            db.flush()
            continue
        text = f"<b>{esc(row.title)}</b>\n\n{esc(row.body)}\n\n<i>{esc(FOOTER)}</i>"
        user_client = client(row.user_id) if is_factory else client
        try:
            message_id = None
            for chunk in split_message(text):
                sent = await user_client.send_message(link.chat_id, chunk)
                if message_id is None:
                    message_id = str(sent.get("message_id") or "") or None
            row.status = "sent"
            row.sent_at = utcnow()
            row.attempts += 1
            row.last_error = None
            row.provider_message_id = message_id
            counts["sent"] += 1
        except TelegramRateLimited as exc:
            row.attempts += 1
            row.last_error = str(sanitize_log_text(exc))[:500]
            delay = min(max(exc.retry_after or 60.0, 1.0), 600.0)
            if row.attempts >= settings.telegram_max_send_attempts:
                row.status = "failed"
                counts["failed"] += 1
            else:
                row.scheduled_for = utcnow() + timedelta(seconds=delay)
                counts["deferred"] += 1
        except TelegramError as exc:
            row.attempts += 1
            row.last_error = str(sanitize_log_text(exc))[:500]
            if row.attempts >= settings.telegram_max_send_attempts:
                row.status = "failed"
                counts["failed"] += 1
            else:
                row.scheduled_for = utcnow() + timedelta(minutes=2 ** row.attempts)
                counts["deferred"] += 1
        db.flush()
    db.commit()
    return counts


# --------------------------------------------------------------------------- #
# Market movement producer (stored bars only; never synthetic, never live)
# --------------------------------------------------------------------------- #


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if not ordered:
        return 0.0
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def scan_market_movements(db: Session, settings: Settings, *, now: datetime | None = None) -> dict:
    """Compare latest stored daily bars with thresholds per watching user."""
    now = now or utcnow()
    instrument_ids = db.scalars(select(WatchlistItem.instrument_id).distinct()).all()
    created = 0
    scanned = 0
    if not instrument_ids:
        return {"created": 0, "scanned": 0}
    bars_by_instrument: dict[str, list[PriceBar]] = {}
    for instrument_id in instrument_ids:
        bars = db.scalars(
            select(PriceBar)
            .where(
                PriceBar.instrument_id == instrument_id,
                PriceBar.interval == "1d",
                PriceBar.is_synthetic.is_(False),
            )
            .order_by(PriceBar.timestamp.desc())
            .limit(25)
        ).all()
        if len(bars) >= 2:
            bars_by_instrument[instrument_id] = list(reversed(bars))
    for instrument_id, bars in bars_by_instrument.items():
        instrument = db.get(Instrument, instrument_id)
        if instrument is None:
            continue
        exchange = db.get(Exchange, instrument.exchange_id) if instrument.exchange_id else None
        latest, previous = bars[-1], bars[-2]
        if not previous.close:
            continue
        move_pct = (latest.close / previous.close - 1) * 100
        prior_volumes = [b.volume for b in bars[:-1] if b.volume]
        median_volume = _median(prior_volumes)
        volume_ratio = (latest.volume / median_volume) if latest.volume and median_volume else 0.0
        scanned += 1
        watchers = db.scalars(
            select(Watchlist.user_id)
            .join(WatchlistItem, WatchlistItem.watchlist_id == Watchlist.id)
            .where(WatchlistItem.instrument_id == instrument_id)
            .distinct()
        ).all()
        trading_day = latest.trading_date.isoformat() if latest.trading_date else latest.timestamp.date().isoformat()
        for user_id in watchers:
            prefs = get_preferences(db, user_id)
            triggers: list[tuple[str, float, str]] = []
            if abs(move_pct) >= prefs.min_price_move_pct:
                triggers.append(("price_move", move_pct, "HIGH" if abs(move_pct) >= 2 * prefs.min_price_move_pct else "NORMAL"))
            if volume_ratio >= 3.0:
                triggers.append(("volume_spike", volume_ratio, "NORMAL"))
            for kind, value, priority in triggers:
                if kind == "price_move":
                    headline = f"{instrument.ticker} moved {move_pct:+.2f}%"
                    detail = f"close {latest.close} vs previous close {previous.close} ({move_pct:+.2f}%)"
                else:
                    headline = f"{instrument.ticker} volume spike {value:.1f}x median"
                    detail = f"latest volume {latest.volume} vs 20-day median {median_volume:.0f} ({value:.1f}x)"
                body = (
                    f"Instrument: {instrument.ticker} ({exchange.code if exchange else 'unknown exchange'})\n"
                    f"Observed: {detail}\n"
                    f"Source: {latest.source} (stored daily bar)\n"
                    f"Timestamp: {format_timestamp(latest.timestamp, exchange.timezone if exchange else 'UTC')}\n"
                    f"Data quality: validation={latest.validation_status or 'unknown'}"
                )
                dedup_key = f"market:{instrument_id}:{trading_day}:{kind}"
                already = db.scalar(
                    select(TelegramDelivery.id).where(
                        TelegramDelivery.user_id == user_id,
                        TelegramDelivery.dedup_key == dedup_key,
                    )
                )
                row = enqueue_alert(
                    db, settings,
                    user_id=user_id,
                    category="market",
                    priority=priority,
                    dedup_key=dedup_key,
                    title=f"Market alert · {headline}",
                    body=body,
                    meta={"instrument_id": instrument_id, "kind": kind, "trading_date": trading_day},
                )
                if row is not None and already is None and row.status == "pending":
                    created += 1
    db.commit()
    return {"created": created, "scanned": scanned}


# --------------------------------------------------------------------------- #
# Briefings / digests (only when source data exists)
# --------------------------------------------------------------------------- #


def build_digest(db: Session, settings: Settings, user_id: str, *, label: str) -> tuple[str, str] | None:
    from app.models.ai import Prediction
    from app.models.events import NewsEvent
    from app.services.market_snapshot import compute_market_indices

    lines: list[str] = []
    indices = compute_market_indices(db)
    usable = [idx for idx in indices if idx.last is not None]
    if usable:
        lines.append("Indices (stored bars):")
        for idx in usable[:8]:
            change = f"{idx.change_pct:+.2f}%" if idx.change_pct is not None else "no change data"
            lines.append(f"- {idx.name}: {idx.last} ({change}) [{idx.source}]")
    events = db.scalars(
        select(NewsEvent).where(NewsEvent.is_synthetic.is_(False)).order_by(NewsEvent.published_at.desc()).limit(3)
    ).all()
    if events:
        from app.models.sources import Source

        source_names = {
            row.id: row.name
            for row in db.scalars(select(Source).where(Source.id.in_([e.source_id for e in events]))).all()
        }
        lines.append("Latest stored events:")
        for event in events:
            lines.append(
                f"- {event.headline} ({source_names.get(event.source_id, 'unknown source')}, "
                f"{event.published_at.date().isoformat()})"
            )
    predictions = db.scalars(
        select(Prediction).where(Prediction.is_synthetic.is_(False)).order_by(Prediction.predicted_at.desc()).limit(3)
    ).all()
    if predictions:
        lines.append("Latest model predictions (unlabelled calibration unless marked):")
        for pred in predictions:
            instrument = db.get(Instrument, pred.instrument_id)
            ticker = instrument.ticker if instrument else "?"
            lines.append(
                f"- {ticker}: {pred.direction} over {pred.horizon_days}d "
                f"(bullish {pred.p_bullish:.0%}/bearish {pred.p_bearish:.0%}/neutral {pred.p_neutral:.0%})"
            )
        lines.append("Model predictions are uncalibrated unless a prediction is marked calibrated.")
    if not lines:
        return None
    return (label, "\n".join(lines))


def run_briefings(db: Session, settings: Settings, *, now: datetime | None = None) -> dict:
    now = now or utcnow()
    sent_or_queued = 0
    links = db.scalars(select(TelegramLink).where(TelegramLink.status == "linked")).all()
    for link in links:
        prefs = get_preferences(db, link.user_id)
        if not prefs.enabled or prefs.paused:
            continue
        if (prefs.categories or {}).get("briefings", True) is False:
            continue
        tz = _tz(prefs.timezone)
        local = now.astimezone(tz)
        digest_t = _parse_hhmm(settings.telegram_digest_time) or time(8, 0)
        due: list[tuple[str, str]] = []
        if local.time() >= digest_t:
            if prefs.digest_frequency == "daily":
                due.append((f"digest:daily:{local.date().isoformat()}", "Daily digest"))
            elif prefs.digest_frequency == "weekly" and local.weekday() == 0:
                due.append((f"digest:weekly:{local.isocalendar().year}-W{local.isocalendar().week:02d}", "Weekly digest"))
        india_now = now.astimezone(ZoneInfo("Asia/Kolkata"))
        if india_now.weekday() < 5 and india_now.time() >= time(15, 35):
            due.append((f"briefing:india-close:{india_now.date().isoformat()}", "India market close"))
        us_now = now.astimezone(ZoneInfo("America/New_York"))
        if us_now.weekday() < 5 and us_now.time() >= time(16, 5):
            due.append((f"briefing:us-close:{us_now.date().isoformat()}", "US market close"))
        for dedup_key, label in due:
            built = build_digest(db, settings, link.user_id, label=label)
            if built is None:
                continue
            title, body = built
            row = enqueue_alert(
                db, settings,
                user_id=link.user_id,
                category="briefings",
                priority="LOW",
                dedup_key=dedup_key,
                title=title,
                body=body,
                meta={"briefing": dedup_key},
                immediate=True,
            )
            if row is not None and row.status == "pending":
                sent_or_queued += 1
    # Centralized group digest: one shared briefing for the verified
    # community (content is platform-wide market intelligence only).
    if (settings.telegram_group_chat_id or "").strip():
        identity = db.scalar(
            select(TelegramIdentity)
            .where(TelegramIdentity.status == "verified")
            .order_by(TelegramIdentity.verified_at.asc())
            .limit(1)
        )
        if identity is not None:
            india_now = now.astimezone(ZoneInfo("Asia/Kolkata"))
            us_now = now.astimezone(ZoneInfo("America/New_York"))
            group_due: list[tuple[str, str]] = []
            if india_now.weekday() < 5 and india_now.time() >= time(15, 35):
                group_due.append((f"group:briefing:india-close:{india_now.date().isoformat()}", "India market close"))
            if us_now.weekday() < 5 and us_now.time() >= time(16, 5):
                group_due.append((f"group:briefing:us-close:{us_now.date().isoformat()}", "US market close"))
            for dedup_key, label in group_due:
                built = build_digest(db, settings, identity.user_id, label=label)
                if built is None:
                    continue
                title, body = built
                row = enqueue_group_alert(
                    db, settings,
                    dedup_key=dedup_key,
                    category="briefings",
                    priority="LOW",
                    title=title,
                    body=body,
                    meta={"briefing": dedup_key},
                )
                if row is not None and row.status == "pending":
                    sent_or_queued += 1
    db.commit()
    return {"queued": sent_or_queued}
