"""Alert prioritisation, deduplication, quiet hours and push dispatch.

Notifications are only created for meaningful events. Every notification is
stored in history even when suppressed. FCM delivery is optional: without
credentials the notification remains in-app with status pending/sent.
"""

from __future__ import annotations

from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import get_logger, sanitize_log_text
from app.db.base import utcnow
from app.models.ai import Prediction
from app.models.events import NewsEvent
from app.models.sources import Source
from app.models.user import Notification, UserSettings
from app.schemas.user import NotificationThresholds

logger = get_logger(__name__)

PRIORITY_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
IMPACT_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}
RANK_PRIORITY = {v: k for k, v in PRIORITY_RANK.items()}
RELIABILITY_CAP = {"A": 3, "B": 3, "C": 2, "D": 1}


def get_thresholds(db: Session, user_id: str | None = None) -> NotificationThresholds:
    query = select(UserSettings).where(UserSettings.key == "notifications")
    if user_id is not None:
        query = query.where(UserSettings.user_id == user_id)
    row = db.scalar(query.order_by(UserSettings.created_at))
    if row is not None:
        try:
            return NotificationThresholds.model_validate(row.value)
        except Exception:
            logger.warning("Invalid notification settings; using defaults")
    return NotificationThresholds()


def _local_now(tz_name: str) -> datetime:
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        tz = timezone.utc
    return datetime.now(tz)


def _parse_hhmm(value: str | None) -> time | None:
    if not value:
        return None
    try:
        hours, minutes = value.split(":")
        return time(int(hours), int(minutes))
    except (ValueError, AttributeError):
        return None


def in_quiet_hours(now_local: datetime, start: str | None, end: str | None) -> bool:
    start_t, end_t = _parse_hhmm(start), _parse_hhmm(end)
    if start_t is None or end_t is None or start_t == end_t:
        return False
    current = now_local.time()
    if start_t < end_t:
        return start_t <= current < end_t
    # Overnight window, e.g. 22:00 -> 07:00
    return current >= start_t or current < end_t


def models_disagree(predictions: list[Prediction], margin: float = 0.20) -> bool:
    """Detect strong disagreement across models for the same instrument/horizon."""
    grouped: dict[tuple[str, int], list[Prediction]] = {}
    for prediction in predictions:
        grouped.setdefault((prediction.instrument_id, prediction.horizon_days), []).append(prediction)
    for group in grouped.values():
        if len(group) < 2:
            continue
        directions = {p.direction for p in group}
        spreads = [
            max(p.p_bullish for p in group) - min(p.p_bullish for p in group),
            max(p.p_bearish for p in group) - min(p.p_bearish for p in group),
        ]
        if len(directions) > 1 and max(spreads) >= margin:
            return True
    return False


def compute_priority(
    event: NewsEvent,
    predictions: list[Prediction],
    source: Source | None,
    *,
    disagreement: bool = False,
) -> str:
    if not predictions:
        return "LOW"
    impact = max((p.impact_category for p in predictions), key=lambda i: IMPACT_RANK.get(i, 0))
    rank = IMPACT_RANK.get(impact, 0)
    evidence = max(p.evidence_quality for p in predictions)
    if evidence < 0.5:
        rank = min(rank, 1)
    reliability = source.reliability_level if source else "B"
    rank = min(rank, RELIABILITY_CAP.get(reliability, 2))
    if disagreement:
        rank = min(3, rank + 1)
    return RANK_PRIORITY.get(rank, "LOW")


class NotificationService:
    def __init__(self, db: Session, settings: Settings):
        self.db = db
        self.settings = settings

    def _store(
        self,
        user_id: str,
        thresholds: NotificationThresholds,
        *,
        dedup_key: str,
        title: str,
        body: str,
        priority: str,
        event_id: str | None = None,
        prediction_id: str | None = None,
        meta: dict | None = None,
    ) -> Notification | None:
        if self.db.scalar(select(Notification.id).where(Notification.dedup_key == dedup_key)):
            return None
        now = utcnow()
        quiet = in_quiet_hours(
            _local_now(thresholds.timezone), thresholds.quiet_hours_start, thresholds.quiet_hours_end
        )
        channel = "push" if thresholds.push_enabled else "dashboard"
        status = "suppressed" if quiet and priority != "CRITICAL" else "pending" if channel == "push" else "sent"
        notification = Notification(
            user_id=user_id,
            event_id=event_id,
            prediction_id=prediction_id,
            title=str(sanitize_log_text(title))[:512],
            body=str(sanitize_log_text(body))[:4000],
            priority=priority,
            channel=channel,
            status=status,
            dedup_key=dedup_key,
            sent_at=now if status == "sent" else None,
            meta={**(meta or {}), "quiet_hours": quiet},
        )
        try:
            with self.db.begin_nested():
                self.db.add(notification)
                self.db.flush()
        except IntegrityError:
            return None
        # Telegram mirror: failed enqueues must never break in-app delivery.
        try:
            from app.services.telegram_dispatch import enqueue_for_notification

            enqueue_for_notification(self.db, self.settings, notification)
        except Exception:
            logger.warning("Telegram enqueue failed for notification %s", notification.id)
        if channel == "push" and status == "pending":
            self.dispatch_push(notification, user_id=user_id)
        return notification

    def on_event_created(
        self, event: NewsEvent, predictions: list[Prediction]
    ) -> list[Notification]:
        """Evaluate per-user event and prediction rules; deduplicate each trigger."""
        from app.models.user import User, Watchlist, WatchlistItem
        from app.models.events import EventEntity

        recipients = self.db.scalars(select(User).where(User.is_active.is_(True))).all()
        entities = self.db.scalars(select(EventEntity).where(EventEntity.event_id == event.id)).all()
        instrument_ids = {entity.instrument_id for entity in entities}
        watchlist_users = set(self.db.scalars(
            select(Watchlist.user_id)
            .join(WatchlistItem, WatchlistItem.watchlist_id == Watchlist.id)
            .where(WatchlistItem.instrument_id.in_(instrument_ids))
            .distinct()
        ).all()) if instrument_ids else set()
        source = self.db.get(Source, event.source_id)
        disagreement = models_disagree(predictions)
        max_relevance = max((entity.relevance for entity in entities), default=0.0)
        max_mapping_confidence = max((entity.confidence for entity in entities), default=0.0)
        verified = any(entity.review_status in {"CONFIRMED", "CORRECTED"} for entity in entities)
        high_impact = any(IMPACT_RANK.get(p.impact_category, 0) >= IMPACT_RANK["high"] for p in predictions)
        created: list[Notification] = []

        for user in recipients:
            thresholds = get_thresholds(self.db, user.id)
            if event.is_synthetic and not thresholds.notify_demo_events:
                continue

            reasons: list[str] = []
            if user.id in watchlist_users and thresholds.notify_on_watchlist_events:
                reasons.append("watchlisted instrument matched")
            if max_relevance >= 0.80 and thresholds.notify_on_high_relevance:
                reasons.append("high entity relevance mapping")
            if verified and high_impact and thresholds.notify_on_verified_high_impact:
                reasons.append("review-verified mapping with high-impact model output")

            if reasons:
                rank = 3 if verified and high_impact else 2 if max_relevance >= 0.80 else 1
                priority = RANK_PRIORITY[rank]
                if PRIORITY_RANK[priority] >= PRIORITY_RANK[thresholds.min_priority]:
                    mapping = max((entity for entity in entities), key=lambda entity: entity.confidence, default=None)
                    body = (
                        f"{event.event_category.replace('_', ' ').title()} · {', '.join(reasons)}. "
                        f"Mapping confidence {mapping.confidence:.0%} ({mapping.mapping_class})"
                        if mapping else f"{event.event_category.replace('_', ' ').title()} · {', '.join(reasons)}."
                    )
                    notification = self._store(
                        user.id, thresholds,
                        dedup_key=f"{user.id}:event:{event.id}",
                        title=f"[{priority}] {event.headline}", body=body, priority=priority,
                        event_id=event.id,
                        prediction_id=predictions[0].id if predictions else None,
                        meta={"trigger": "event", "reasons": reasons,
                              "mapping_confidence": max_mapping_confidence,
                              "verification_status": "verified" if verified else "unverified",
                              "is_synthetic": event.is_synthetic},
                    )
                    if notification:
                        created.append(notification)

            if thresholds.notify_on_new_predictions and predictions:
                for prediction in predictions:
                    priority = compute_priority(event, [prediction], source, disagreement=disagreement)
                    if PRIORITY_RANK[priority] < PRIORITY_RANK[thresholds.min_priority]:
                        continue
                    if prediction.confidence < thresholds.min_confidence:
                        continue
                    if IMPACT_RANK.get(prediction.impact_category, 0) < IMPACT_RANK[thresholds.min_impact]:
                        continue
                    if disagreement and not thresholds.notify_on_model_disagreement:
                        continue
                    probability = max(prediction.p_bullish, prediction.p_bearish, prediction.p_neutral)
                    body = (
                        f"Model output: {prediction.direction.upper()} · {probability:.0%} directional probability · "
                        f"{prediction.horizon_days}-day horizon · {prediction.impact_category.upper()} model category."
                    )
                    if disagreement:
                        body += " Models disagree."
                    notification = self._store(
                        user.id, thresholds,
                        dedup_key=f"{user.id}:prediction:{prediction.id}",
                        title=f"[{priority}] New prediction · {event.headline}", body=body,
                        priority=priority, event_id=event.id, prediction_id=prediction.id,
                        meta={"trigger": "new_prediction", "instrument_id": prediction.instrument_id,
                              "horizon_days": prediction.horizon_days,
                              "is_calibrated": prediction.is_calibrated,
                              "is_synthetic": prediction.is_synthetic},
                    )
                    if notification:
                        created.append(notification)
        return created

    def on_prediction_outcome(self, prediction: Prediction, outcome) -> list[Notification]:
        """Notify users when a stored, actual outcome becomes available."""
        from app.models.user import User

        event = self.db.get(NewsEvent, prediction.event_id)
        recipients = self.db.scalars(select(User).where(User.is_active.is_(True))).all()
        created: list[Notification] = []
        for user in recipients:
            thresholds = get_thresholds(self.db, user.id)
            if not thresholds.notify_on_prediction_outcomes:
                continue
            if outcome.is_synthetic and not thresholds.notify_demo_events:
                continue
            priority = compute_priority(event, [prediction], self.db.get(Source, event.source_id) if event else None)
            if PRIORITY_RANK[priority] < PRIORITY_RANK[thresholds.min_priority]:
                continue
            actual = f"Actual stored outcome: {outcome.outcome_label}"
            if outcome.abnormal_return is not None:
                actual += f" · abnormal return {outcome.abnormal_return:+.2%}"
            notification = self._store(
                user.id, thresholds,
                dedup_key=f"{user.id}:outcome:{prediction.id}",
                title=f"[{priority}] Prediction outcome available",
                body=actual + f" · {prediction.horizon_days}-day horizon.",
                priority=priority, event_id=prediction.event_id, prediction_id=prediction.id,
                meta={"trigger": "prediction_outcome", "outcome_label": outcome.outcome_label,
                      "is_synthetic": outcome.is_synthetic},
            )
            if notification:
                created.append(notification)
        return created

    def on_provider_warning(self, source: Source, outcome: str, message: str | None = None) -> list[Notification]:
        """Create an in-app provider warning once per user/source/outcome/day."""
        from app.models.user import User

        if not source or not outcome:
            return []
        recipients = self.db.scalars(select(User).where(User.is_active.is_(True))).all()
        today = utcnow().date().isoformat()
        priority = "HIGH" if outcome.upper() == "RATE_LIMITED" else "MEDIUM"
        created: list[Notification] = []
        for user in recipients:
            thresholds = get_thresholds(self.db, user.id)
            if not thresholds.notify_on_provider_warnings or PRIORITY_RANK[priority] < PRIORITY_RANK[thresholds.min_priority]:
                continue
            notification = self._store(
                user.id, thresholds,
                dedup_key=f"{user.id}:provider:{source.id}:{outcome.upper()}:{today}",
                title=f"[{priority}] Provider warning · {source.name}",
                body=f"Provider status: {outcome.upper()}. {message or 'Review source health and recent runs.'}",
                priority=priority,
                meta={"trigger": "provider_warning", "source_id": source.id, "outcome": outcome.upper()},
            )
            if notification:
                created.append(notification)
        return created

    def on_data_quality_warning(
        self, instrument_id: str, issue_code: str, severity: str, source: str,
    ) -> list[Notification]:
        """Record one deduplicated in-app warning per instrument/issue/day."""
        from app.models.market import Instrument
        from app.models.user import User

        instrument = self.db.get(Instrument, instrument_id)
        recipients = self.db.scalars(select(User).where(User.is_active.is_(True))).all()
        today = utcnow().date().isoformat()
        priority = "HIGH" if severity.upper() == "REJECT" else "MEDIUM"
        created: list[Notification] = []
        for user in recipients:
            thresholds = get_thresholds(self.db, user.id)
            if not thresholds.notify_on_data_quality_warnings:
                continue
            if PRIORITY_RANK[priority] < PRIORITY_RANK[thresholds.min_priority]:
                continue
            notification = self._store(
                user.id, thresholds,
                dedup_key=f"{user.id}:data-quality:{instrument_id}:{issue_code}:{today}",
                title=f"[{priority}] Stored price data warning · {instrument.ticker if instrument else 'instrument'}",
                body=f"Price row marked {severity.upper()} ({issue_code}) from {source}. Review data quality before relying on this observation.",
                priority=priority,
                meta={"trigger": "data_quality_warning", "instrument_id": instrument_id,
                      "issue_code": issue_code, "severity": severity.upper(), "source": source},
            )
            if notification:
                created.append(notification)
        return created

    def dispatch_push(self, notification: Notification, user_id: str | None = None) -> bool:
        """Send via FCM when configured; otherwise leave pending honestly."""
        if not self.settings.fcm_enabled or not self.settings.fcm_service_account_json:
            notification.status = "failed"
            notification.meta = {
                **notification.meta,
                "dispatch_error": "PUSH_NOT_CONFIGURED",
                "delivery_status": "PUSH_NOT_CONFIGURED",
            }
            return False
        query = select(UserSettings).where(UserSettings.key == "push_tokens")
        if user_id is not None:
            query = query.where(UserSettings.user_id == user_id)
        tokens_row = self.db.scalar(query)
        tokens = (tokens_row.value or {}).get("tokens", []) if tokens_row else []
        if not tokens:
            notification.status = "failed"
            notification.meta = {
                **notification.meta,
                "delivery_status": "NO_REGISTERED_DEVICE",
                "dispatch_error": "No registered device tokens",
            }
            return False
        try:
            import firebase_admin
            from firebase_admin import credentials, messaging

            if not firebase_admin._apps:  # lazy singleton init
                cred = credentials.Certificate(self.settings.fcm_service_account_json)
                firebase_admin.initialize_app(cred)
            message = messaging.MulticastMessage(
                tokens=tokens,
                notification=messaging.Notification(
                    title=notification.title, body=notification.body
                ),
                data={"event_id": notification.event_id or "", "notification_id": notification.id},
            )
            response = messaging.send_each_for_multicast(message)
            notification.status = "sent" if response.success_count > 0 else "failed"
            notification.sent_at = utcnow() if response.success_count > 0 else None
            notification.meta = {
                **notification.meta,
                "delivery_status": "sent" if response.success_count > 0 else "failed",
                "push_success": response.success_count,
                "push_failure": response.failure_count,
            }
            return response.success_count > 0
        except Exception as exc:  # never crash the pipeline on push failure
            logger.warning("FCM dispatch failed: %s", exc)
            notification.status = "failed"
            notification.meta = {
                **notification.meta,
                "delivery_status": "failed",
                "dispatch_error": str(sanitize_log_text(exc))[:500],
            }
            return False
