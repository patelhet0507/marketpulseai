"""Telegram command handlers (/start, /overview, /analyze, ...).

Every reply is built from stored MarketPulse data via existing services and
queries - nothing is fabricated. Commands other than /start, /help, /link
and /status require a linked chat; data is always scoped to the linked
user (watchlists, preferences) or to global market records (news,
predictions), never to another user's private data.

Observed facts, model predictions and data-quality notes are labelled as
separate sections in every substantive reply.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import sanitize_log_text
from app.db.base import utcnow
from app.models.ai import ModelRegistry, Prediction
from app.models.events import EventEntity, NewsEvent
from app.models.market import Exchange, Instrument, PriceBar
from app.models.sources import Source
from app.models.telegram import TelegramDelivery
from app.models.user import Watchlist, WatchlistItem
from app.services.telegram import (
    CATEGORIES,
    TelegramLinkError,
    TelegramVerificationError,
    _aware,
    create_group_invitation,
    esc,
    format_message,
    format_timestamp,
    get_identity_for_telegram_user,
    get_link_for_chat,
    get_links_for_chat,
    get_membership_for_user,
    get_preferences,
    redeem_link_code,
    redeem_verification_code,
    split_message,
    touch_link,
    unlink_chat,
)
from app.services.telegram_client import TelegramError
from app.services.telegram_dispatch import build_digest

logger = logging.getLogger(__name__)

FOOTER = "Research information only - not a trade instruction."
COMMANDS = (
    "/start /help /link /unlink /overview /watchlist /analyze SYMBOL /news "
    "/predictions /alerts /health /digest /pause /resume /status"
)


async def _reply(client, chat_id: str, text: str) -> int:
    sent = 0
    for chunk in split_message(text):
        await client.send_message(chat_id, chunk)
        sent += 1
    return sent


def _help_text(linked: bool) -> str:
    lines = [
        "Commands:",
        "/overview - stored market overview",
        "/watchlist - your tracked instruments",
        "/analyze SYMBOL - stored price/quality/prediction summary (SYMBOL or SYMBOL:EXCHANGE)",
        "/news - latest stored financial news",
        "/predictions - latest available model predictions",
        "/alerts - view or toggle alert preferences (e.g. /alerts news off)",
        "/health - pipeline and provider health",
        "/digest - latest available intelligence briefing",
        "/pause, /resume - pause or resume notifications",
        "/status - connection and notification status",
        "/unlink - disconnect this chat",
    ]
    if not linked:
        lines.append("")
        lines.append("This chat is not linked yet. Open MarketPulse Settings -> Telegram, generate a linking code, then send /link CODE here.")
    return format_message("MarketPulse AI Telegram", [(None, "\n".join(esc(line) for line in lines))], footer=FOOTER)


def _resolve_instrument(db: Session, symbol: str) -> Instrument | list[Instrument] | None:
    symbol = symbol.strip().upper()
    exchange_hint = None
    if ":" in symbol:
        symbol, exchange_hint = symbol.split(":", 1)
    query = select(Instrument).where(Instrument.ticker == symbol)
    if exchange_hint:
        query = query.join(Exchange, Exchange.id == Instrument.exchange_id).where(
            Exchange.code == exchange_hint.upper()
        )
    rows = db.scalars(query.order_by(Instrument.ticker)).all()
    if rows:
        return rows[0] if len(rows) == 1 else rows
    like = f"%{symbol}%"
    row = db.scalar(
        select(Instrument)
        .where(
            Instrument.is_active.is_(True),
            (Instrument.name.ilike(like)) | (Instrument.ticker.ilike(like)),
        )
        .order_by(Instrument.ticker)
        .limit(1)
    )
    return row


def _latest_bars(db: Session, instrument_id: str, limit: int = 25) -> list[PriceBar]:
    rows = db.scalars(
        select(PriceBar)
        .where(PriceBar.instrument_id == instrument_id, PriceBar.interval == "1d")
        .order_by(PriceBar.timestamp.desc())
        .limit(limit)
    ).all()
    return list(reversed(rows))


async def _handle_join_request(db: Session, settings: Settings, client, update: dict) -> int:
    """Approve only verified, eligible identities; decline everyone else.

    Race-safe: atomically claim the pending membership row before calling
    Telegram. Only the verified Telegram numeric user ID bound to that
    invitation is approved; forwarded links used by any other identity are
    declined. The invite link is revoked after successful approval and the
    membership is marked joined+consumed. Telegram API failures never mark
    joined.
    """
    from sqlalchemy import update as sql_update
    from app.models.telegram import TelegramMembership
    from app.models.user import User

    request = update.get("chat_join_request") or {}
    chat = request.get("chat") or {}
    sender = request.get("from") or {}
    chat_id = str(chat.get("id") or "")
    telegram_user_id = str(sender.get("id") or "")
    group_id = (settings.telegram_group_chat_id or "").strip()
    if not chat_id or not telegram_user_id or (group_id and chat_id != group_id):
        return 0

    identity = get_identity_for_telegram_user(db, telegram_user_id)
    membership = get_membership_for_user(db, identity.user_id) if identity is not None else None
    now = utcnow()
    invite_valid = (
        identity is not None
        and membership is not None
        and membership.telegram_user_id == telegram_user_id
        and membership.status in ("invited", "join_requested")
        and (membership.invite_expires_at is None or _aware(membership.invite_expires_at) > now)
    )
    account = db.get(User, identity.user_id) if identity is not None else None
    if not (invite_valid and account is not None and account.is_active and group_id):
        try:
            await client.decline_chat_join_request(chat_id, telegram_user_id)
        except TelegramError:
            logger.warning("telegram.join_request_decline_failed tg_user=%s", sanitize_log_text(telegram_user_id))
        if membership is not None and membership.status in ("invited", "join_requested") and (membership.telegram_user_id != telegram_user_id or identity is None):
            membership.status = "declined"
            db.flush()
        logger.info("telegram.join_request_declined tg_user=%s reason=identity_mismatch_or_invalid_invite", sanitize_log_text(telegram_user_id))
        return 1

    # Atomic claim prevents two simultaneous requests racing to approval.
    claimed = db.execute(
        sql_update(TelegramMembership)
        .where(
            TelegramMembership.id == membership.id,
            TelegramMembership.status.in_(["invited", "join_requested"]),
            TelegramMembership.telegram_user_id == telegram_user_id,
        )
        .values(status="join_requested")
    ).rowcount
    db.flush()
    if not claimed:
        try:
            await client.decline_chat_join_request(chat_id, telegram_user_id)
        except TelegramError:
            pass
        logger.info("telegram.join_request_declined tg_user=%s reason=already_claimed", sanitize_log_text(telegram_user_id))
        return 1

    try:
        await client.approve_chat_join_request(chat_id, telegram_user_id)
    except TelegramError:
        # Do NOT mark joined on approval failure; leave as join_requested so it can be retried/expired.
        logger.warning("telegram.join_request_approve_failed tg_user=%s", sanitize_log_text(telegram_user_id))
        db.flush()
        return 1

    # Revoke the one-time invite link so it cannot be reused.
    if membership.invite_link:
        try:
            await client.revoke_chat_invite_link(group_id, membership.invite_link)
            logger.info("telegram.invite_revoked user_id=%s", sanitize_log_text(identity.user_id))
        except TelegramError:
            logger.warning("telegram.invite_revoke_failed user_id=%s", sanitize_log_text(identity.user_id))

    membership.status = "joined"
    membership.joined_at = now
    membership.invite_link = None  # consumed
    db.flush()
    logger.info("telegram.membership_joined user_id=%s tg_user=%s", sanitize_log_text(identity.user_id), sanitize_log_text(telegram_user_id))
    return 1


async def _verify_and_invite(db: Session, settings: Settings, client, chat_id: str, sender: dict, code: str) -> str:
    """Redeem a verification code, create a one-time invite, email it.

    The invite link is NEVER returned to chat/API. It is sent only to the
    account's registered email address.
    """
    from app.models.user import User
    from app.services.email import send_group_invite_email

    identity = redeem_verification_code(
        db, settings,
        telegram_user_id=str(sender.get("id") or ""),
        username=(str(sender.get("username")) if sender.get("username") else None),
        code=code,
    )
    db.flush()
    account = db.get(User, identity.user_id)
    email_to = (account.email or "").strip() if account is not None else ""
    if not email_to:
        logger.warning("telegram.invite_email_skipped user_id=%s reason=no_email", sanitize_log_text(identity.user_id))
        return "Verified. Your Telegram identity is linked, but no registered email address was found for your account, so the group invitation could not be emailed. Add a verified email in MarketPulseAI and request a fresh invitation from Settings -> Telegram."

    try:
        invite = await create_group_invitation(db, settings, identity, client=client)
    except TelegramError:
        logger.warning("telegram.invite_create_failed user_id=%s", sanitize_log_text(identity.user_id))
        return "Verified. Your Telegram identity is linked, but the group invitation could not be created right now. Request a fresh invitation from MarketPulse Settings -> Telegram."

    if not invite:
        return "Verified. Your Telegram identity is linked. The private group is not configured yet; ask the administrator to finish Telegram group setup."

    sent = False
    try:
        sent = send_group_invite_email(settings, to=email_to, invite_link=invite, expires_minutes=10)
    except Exception:
        logger.exception("telegram.invite_email_failed user_id=%s", sanitize_log_text(identity.user_id))
    if not sent:
        # Revoke the unsent link so an emailed-but-undelivered link cannot linger.
        try:
            group_id = (settings.telegram_group_chat_id or "").strip()
            if group_id:
                await client.revoke_chat_invite_link(group_id, invite)
        except Exception:
            pass
        membership = get_membership_for_user(db, identity.user_id)
        if membership is not None and membership.invite_link == invite:
            membership.invite_link = None
            membership.status = "revoked"
            db.flush()
        logger.warning("telegram.invite_email_not_sent user_id=%s", sanitize_log_text(identity.user_id))
        return "Verified. Your Telegram identity is linked, but the invitation email could not be delivered. Check email configuration and request a fresh invitation from MarketPulse Settings -> Telegram."

    logger.info("telegram.invite_emailed user_id=%s", sanitize_log_text(identity.user_id))
    return (
        "Verified. Your Telegram identity is linked to your MarketPulseAI account. "
        "A one-time private group invitation link (expires in 10 minutes) was sent to your registered email address. "
        "Open it with this same verified Telegram account. Do not forward the link."
    )


async def handle_update(db: Session, settings: Settings, client, update: dict, *, bot_user_id: str | None = None) -> int:
    if update.get("chat_join_request"):
        return await _handle_join_request(db, settings, client, update)
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = str(chat.get("id") or "")
    text = str(message.get("text") or "").strip()
    if not chat_id or not text:
        return 0
    sender = message.get("from") or {}
    parts = text.split()
    command = parts[0].lower().split("@")[0]
    args = parts[1:]

    all_links = get_links_for_chat(db, chat_id)
    if bot_user_id:
        # Personal-bot webhook: only this bot owner's account is in scope.
        link = next((candidate for candidate in all_links if candidate.user_id == bot_user_id), None)
    else:
        link = all_links[0] if all_links else None
    if link is not None:
        touch_link(db, link)
        db.flush()

    try:
        # Plain single-token message = verification code sent personally.
        if not text.startswith("/") and len(parts) == 1 and 6 <= len(parts[0]) <= 64:
            try:
                body = await _verify_and_invite(db, settings, client, chat_id, sender, parts[0])
            except TelegramVerificationError as exc:
                return await _reply(client, chat_id, format_message("Verification failed", [(None, esc(str(exc)))], footer=FOOTER))
            return await _reply(client, chat_id, format_message("MarketPulse AI", [(None, esc(body))], footer=FOOTER))
        if command == "/start":
            # Deep-link entry (t.me/<bot>?start=CODE from the web UI): the
            # payload is a linking code, redeem it immediately so connecting
            # to the common bot is a single tap. One chat may link to many
            # accounts on the shared bot.
            if args:
                # Verification codes (central group flow) take precedence;
                # legacy chat-link codes still work as fallback.
                try:
                    body = await _verify_and_invite(db, settings, client, chat_id, sender, args[0])
                    return await _reply(client, chat_id, format_message("MarketPulse AI", [(None, esc(body))], footer=FOOTER))
                except TelegramVerificationError as exc:
                    if "different" in str(exc):
                        return await _reply(client, chat_id, format_message("Verification failed", [(None, esc(str(exc)))], footer=FOOTER))
                try:
                    linked = redeem_link_code(
                        db, settings,
                        chat_id=chat_id,
                        telegram_user_id=str(sender.get("id") or "") or None,
                        username=(str(sender.get("username")) if sender.get("username") else None),
                        code=args[0],
                    )
                    if bot_user_id and linked.user_id != bot_user_id:
                        db.rollback()
                        return await _reply(client, chat_id, format_message("Link failed", [(None, esc("That code belongs to a different account than this bot."))], footer=FOOTER))
                except TelegramLinkError as exc:
                    return await _reply(client, chat_id, format_message("Link failed", [(None, esc(str(exc)))], footer=FOOTER))
                db.flush()
                body = "Linked. This common MarketPulse bot now connects this chat to your account. Send /help for commands."
                return await _reply(client, chat_id, format_message("MarketPulse AI", [(None, esc(body))], footer=FOOTER))
            if link is not None:
                accounts = len(get_links_for_chat(db, chat_id))
                body = "This chat is linked to your MarketPulse account. Send /help for commands."
                if accounts > 1:
                    body = f"This chat is linked to {accounts} MarketPulse accounts on the common bot. Send /help for commands."
            else:
                body = (
                    "Welcome. This is the common MarketPulse bot for all accounts. "
                    "Open MarketPulse AI -> Settings -> Telegram, generate your verification code, "
                    "then send it here personally (or tap Connect in Telegram). Codes expire in 5 minutes and are single-use; never share yours."
                )
            return await _reply(client, chat_id, format_message("MarketPulse AI", [(None, esc(body))], footer=FOOTER))
        if command == "/help":
            return await _reply(client, chat_id, _help_text(link is not None))
        if command == "/link":
            if not args:
                body = (
                    "Generate a code in MarketPulse (Settings -> Telegram), then send /link CODE here. "
                    "The code expires in 10 minutes and can be used once."
                )
                return await _reply(client, chat_id, format_message("Link Telegram", [(None, esc(body))], footer=FOOTER))
            try:
                linked = redeem_link_code(
                    db, settings,
                    chat_id=chat_id,
                    telegram_user_id=str(sender.get("id") or "") or None,
                    username=(str(sender.get("username")) if sender.get("username") else None),
                    code=args[0],
                )
                if bot_user_id and linked.user_id != bot_user_id:
                    db.rollback()
                    return await _reply(client, chat_id, format_message("Link failed", [(None, esc("That code belongs to a different account than this bot."))], footer=FOOTER))
            except TelegramLinkError as exc:
                return await _reply(client, chat_id, format_message("Link failed", [(None, esc(str(exc)))], footer=FOOTER))
            db.flush()
            body = "Linked. Notifications follow your MarketPulse Telegram preferences. Send /help for commands."
            return await _reply(client, chat_id, format_message("MarketPulse AI", [(None, esc(body))], footer=FOOTER))
        if command == "/status" and link is None:
            body = "Not linked. Generate a linking code in MarketPulse Settings -> Telegram, then send /link CODE."
            return await _reply(client, chat_id, format_message("Status", [(None, esc(body))], footer=FOOTER))
        if link is None:
            body = "This chat is not linked to a MarketPulse account, so I cannot show account data. Send /start for linking instructions."
            return await _reply(client, chat_id, format_message("Not linked", [(None, esc(body))], footer=FOOTER))

        user_id = link.user_id
        prefs = get_preferences(db, user_id)

        if command == "/status":
            last_sent = db.scalar(
                select(TelegramDelivery.sent_at)
                .where(TelegramDelivery.user_id == user_id, TelegramDelivery.status == "sent")
                .order_by(TelegramDelivery.sent_at.desc())
                .limit(1)
            )
            body = (
                f"Linked{' as @' + esc(link.telegram_username) if link.telegram_username else ''} · "
                f"notifications {'PAUSED' if prefs.paused else 'on' if prefs.enabled else 'off'} · "
                f"minimum priority {esc(prefs.minimum_priority)} · timezone {esc(prefs.timezone)}"
                + (f"\nLast delivered: {format_timestamp(last_sent, prefs.timezone)}" if last_sent else "\nNo Telegram delivery recorded yet.")
            )
            return await _reply(client, chat_id, format_message("Status", [(None, body)], footer=FOOTER))

        if command == "/unlink":
            removed = unlink_chat(db, chat_id)
            db.flush()
            body = "This chat is disconnected from all MarketPulse accounts. No further Telegram notifications will be sent to it."
            if removed > 1:
                body = f"This chat was unlinked from {removed} MarketPulse accounts. No further Telegram notifications will be sent to it."
            return await _reply(client, chat_id, format_message("Unlinked", [(None, esc(body))], footer=FOOTER))

        if command in {"/pause", "/resume"}:
            prefs.paused = command == "/pause"
            db.flush()
            state = "paused" if prefs.paused else "resumed"
            return await _reply(client, chat_id, format_message("Notifications", [(None, esc(f"Telegram notifications {state}."))], footer=FOOTER))

        if command == "/alerts":
            if args and args[0].lower() in {"on", "off", "pause", "resume"}:
                action = args[0].lower()
                if action == "on":
                    prefs.enabled, prefs.paused = True, False
                elif action == "off":
                    prefs.enabled = False
                elif action == "pause":
                    prefs.paused = True
                else:
                    prefs.paused = False
                db.flush()
            elif len(args) >= 2 and args[0].lower() in CATEGORIES and args[1].lower() in {"on", "off"}:
                categories = dict(prefs.categories or {})
                categories[args[0].lower()] = args[1].lower() == "on"
                prefs.categories = categories
                db.flush()
            cats = prefs.categories if isinstance(prefs.categories, dict) else {}
            body = (
                f"Enabled: {'yes' if prefs.enabled else 'no'} · Paused: {'yes' if prefs.paused else 'no'}\n"
                + "\n".join(
                    f"- {name}: {'on' if cats.get(name, True) else 'off'} ({name} on|off to change)"
                    for name in CATEGORIES
                )
                + f"\nMinimum priority: {esc(prefs.minimum_priority)} · min price move: {prefs.min_price_move_pct:.1f}% · "
                f"cooldown: {prefs.cooldown_minutes}m · timezone {esc(prefs.timezone)}"
                + "\nFine-grained settings (quiet hours, digest frequency) are in MarketPulse Settings -> Telegram."
            )
            return await _reply(client, chat_id, format_message("Alert preferences", [(None, body)], footer=FOOTER))

        if command == "/overview":
            from app.services.market_snapshot import compute_market_indices

            indices = [idx for idx in compute_market_indices(db) if idx.last is not None]
            since = utcnow() - timedelta(hours=24)
            event_count = db.scalar(
                select(func.count()).select_from(NewsEvent).where(NewsEvent.published_at >= since)
            ) or 0
            pred_count = db.scalar(
                select(func.count()).select_from(Prediction).where(Prediction.predicted_at >= since)
            ) or 0
            sections: list[tuple[str | None, str]] = []
            if indices:
                lines = []
                for idx in indices[:8]:
                    change = f"{idx.change_pct:+.2f}%" if idx.change_pct is not None else "no change data"
                    demo = " (demo)" if idx.is_synthetic else ""
                    lines.append(f"- {esc(idx.name)}: {idx.last} ({change}) [{esc(idx.source)}]{demo}")
                sections.append(("Stored index snapshots", "\n".join(lines)))
            else:
                sections.append((None, esc("No index instruments have stored price bars yet, so no market overview can be shown.")))
            sections.append(("Stored activity (24h)", f"Events: {event_count} · Predictions: {pred_count}"))
            sections.append((None, esc("Counts and prices are from stored records only; delays depend on the configured provider.")))
            return await _reply(client, chat_id, format_message("Market overview", sections, footer=FOOTER))

        if command == "/watchlist":
            items = db.execute(
                select(Instrument, Exchange.code)
                .join(WatchlistItem, WatchlistItem.instrument_id == Instrument.id)
                .join(Watchlist, Watchlist.id == WatchlistItem.watchlist_id)
                .join(Exchange, Exchange.id == Instrument.exchange_id)
                .where(Watchlist.user_id == user_id)
                .order_by(Instrument.ticker)
            ).all()
            if not items:
                body = "Your watchlists have no instruments yet. Add some in MarketPulse first."
                return await _reply(client, chat_id, format_message("Watchlist", [(None, esc(body))], footer=FOOTER))
            lines = []
            for instrument, code in items:
                bars = _latest_bars(db, instrument.id, limit=2)
                if bars:
                    last = bars[-1]
                    change = ((last.close / bars[-2].close - 1) * 100) if len(bars) == 2 and bars[-2].close else None
                    entry = f"- {esc(instrument.ticker)} ({esc(code)}): {last.close}"
                    if change is not None:
                        entry += f" ({change:+.2f}% vs previous stored bar)"
                    lines.append(entry)
                else:
                    lines.append(f"- {esc(instrument.ticker)} ({esc(code)}): no stored prices")
            return await _reply(client, chat_id, format_message("Watchlist", [(None, "\n".join(lines))], footer=FOOTER))

        if command == "/analyze":
            if not args:
                body = "Usage: /analyze SYMBOL (or SYMBOL:EXCHANGE, e.g. /analyze RELIANCE:NSE)."
                return await _reply(client, chat_id, format_message("Analyze", [(None, esc(body))], footer=FOOTER))
            resolved = _resolve_instrument(db, args[0])
            if isinstance(resolved, list):
                body = "That ticker exists on multiple exchanges: " + ", ".join(
                    f"{esc(row.ticker)}:{esc(db.get(Exchange, row.exchange_id).code if db.get(Exchange, row.exchange_id) else '?')}"
                    for row in resolved
                ) + ". Retry with SYMBOL:EXCHANGE."
                return await _reply(client, chat_id, format_message("Analyze", [(None, body)], footer=FOOTER))
            if resolved is None:
                body = f"No instrument matching {esc(args[0].upper())} exists in the stored universe. Import it in MarketPulse first."
                return await _reply(client, chat_id, format_message("Analyze", [(None, body)], footer=FOOTER))
            instrument = resolved
            exchange = db.get(Exchange, instrument.exchange_id)
            bars = _latest_bars(db, instrument.id, limit=120)
            sections = []
            if bars:
                last = bars[-1]
                span = f"{format_timestamp(bars[0].timestamp, exchange.timezone if exchange else None)} → {format_timestamp(last.timestamp, exchange.timezone if exchange else None)}"
                facts = (
                    f"Latest stored close: {last.close} ({esc(last.source)}) at {format_timestamp(last.timestamp, exchange.timezone if exchange else None)}\n"
                    f"Stored daily bars: {len(bars)} shown ({span})\n"
                    f"Validation: {esc(last.validation_status or 'unknown')}"
                    + (" · SYNTHETIC DEMO BARS" if last.is_synthetic else "")
                )
                if len(bars) >= 6 and bars[-6].close:
                    facts += f"\n5-bar change: {(last.close / bars[-6].close - 1) * 100:+.2f}%"
                sections.append(("Observed facts (stored data)", facts))
            else:
                sections.append(("Observed facts (stored data)", esc("No stored price bars for this instrument.")))
            events = db.scalars(
                select(NewsEvent)
                .join(EventEntity, EventEntity.event_id == NewsEvent.id)
                .where(EventEntity.instrument_id == instrument.id)
                .order_by(NewsEvent.published_at.desc())
                .limit(3)
            ).all()
            if events:
                ev_lines = []
                for event in events:
                    source = db.get(Source, event.source_id)
                    ev_lines.append(f"- {esc(event.headline)} [{esc(source.name if source else 'unknown source')}]")
                sections.append(("Linked stored events (association, not causation)", "\n".join(ev_lines)))
            pred_rows = db.execute(
                select(Prediction, ModelRegistry.name)
                .join(ModelRegistry, ModelRegistry.id == Prediction.model_id)
                .where(Prediction.instrument_id == instrument.id)
                .order_by(Prediction.predicted_at.desc())
                .limit(3)
            ).all()
            if pred_rows:
                pred_lines = []
                for pred, model_name in pred_rows:
                    calib = "calibrated" if pred.is_calibrated else "uncalibrated"
                    pred_lines.append(
                        f"- {esc(model_name)}: {esc(pred.direction)} {pred.horizon_days}d "
                        f"(bullish {pred.p_bullish:.0%} / bearish {pred.p_bearish:.0%} / neutral {pred.p_neutral:.0%}, {calib})"
                    )
                sections.append(("Model predictions (research output, not observed facts)", "\n".join(pred_lines)))
            else:
                sections.append(("Model predictions", esc("No stored predictions for this instrument yet.")))
            title = f"{instrument.ticker} ({exchange.code if exchange else 'unknown exchange'})"
            return await _reply(client, chat_id, format_message(title, sections, footer=FOOTER))

        if command == "/news":
            events = db.scalars(
                select(NewsEvent).order_by(NewsEvent.published_at.desc()).limit(5)
            ).all()
            if not events:
                body = "No stored news events yet. Run ingestion in MarketPulse first."
                return await _reply(client, chat_id, format_message("News", [(None, esc(body))], footer=FOOTER))
            lines = []
            for event in events:
                source = db.get(Source, event.source_id)
                demo = " [demo]" if event.is_synthetic else ""
                lines.append(
                    f"- {esc(event.headline)}{demo}\n  {esc(source.name if source else 'unknown source')} · "
                    f"{format_timestamp(event.published_at, prefs.timezone)}"
                )
            return await _reply(client, chat_id, format_message("Latest stored news", [(None, "\n".join(lines))], footer=FOOTER))

        if command == "/predictions":
            rows = db.execute(
                select(Prediction, Instrument, ModelRegistry.name)
                .join(Instrument, Instrument.id == Prediction.instrument_id)
                .join(ModelRegistry, ModelRegistry.id == Prediction.model_id)
                .order_by(Prediction.predicted_at.desc())
                .limit(5)
            ).all()
            if not rows:
                body = "No stored predictions yet. Predictions appear after events are matched and models run."
                return await _reply(client, chat_id, format_message("Predictions", [(None, esc(body))], footer=FOOTER))
            lines = []
            for pred, instrument, model_name in rows:
                calib = "calibrated" if pred.is_calibrated else "uncalibrated"
                lines.append(
                    f"- {esc(instrument.ticker)} via {esc(model_name)}: {esc(pred.direction)} {pred.horizon_days}d "
                    f"(bullish {pred.p_bullish:.0%} / bearish {pred.p_bearish:.0%} / neutral {pred.p_neutral:.0%}, {calib})"
                )
            body = "\n".join(lines) + "\n\nModel predictions are research output, not observed market facts."
            return await _reply(client, chat_id, format_message("Latest predictions", [(None, body)], footer=FOOTER))

        if command == "/health":
            from app.services.health import check_database
            from app.services.market_quality import market_quality_summary
            from app.services.provider_health import build_connector_health

            component, _error = check_database(db, settings)
            connectors = build_connector_health(db, settings)
            quality = market_quality_summary(db, settings)
            lines = [
                f"Database: {esc(component.state)}",
                f"Connectors: {connectors.active_connectors} active · {connectors.failed_connectors} failing · "
                f"{connectors.rate_limited_24h} rate-limited (24h)",
                f"Market data: {quality.instruments_total} instruments · {quality.instruments_stale} stale · "
                f"{quality.open_issues} open quality issues · latest bar "
                f"{format_timestamp(quality.latest_bar_at, prefs.timezone) if quality.latest_bar_at else 'none'}",
                f"Telegram bot configured: {'yes' if settings.telegram_configured else 'no'}",
            ]
            return await _reply(client, chat_id, format_message("System health", [(None, "\n".join(lines))], footer=FOOTER))

        if command == "/digest":
            built = build_digest(db, settings, user_id, label="Daily digest")
            if built is None:
                body = "No briefing can be generated yet: no stored index bars, events, or predictions are available."
                return await _reply(client, chat_id, format_message("Digest unavailable", [(None, esc(body))], footer=FOOTER))
            title, body = built
            sections = [(None, esc(body))]
            return await _reply(client, chat_id, format_message(title, sections, footer=FOOTER))

        body = f"Unknown command. Available: {esc(COMMANDS)}"
        return await _reply(client, chat_id, format_message("MarketPulse AI", [(None, body)], footer=FOOTER))
    except TelegramError:
        logger.warning("Telegram command reply failed: %s", sanitize_log_text(command))
        raise
