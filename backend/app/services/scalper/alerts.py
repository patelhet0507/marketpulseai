"""Configurable, deduplicated research alerts for Scalper Mode.

Uses the existing ``TelegramDelivery`` queue via ``enqueue_alert``. Alerts are
informational only and are never trading orders. Stale or missing observations
never trigger an alert.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.core.config import Settings
from app.db.base import utcnow
from app.models.scalper import ScalperAlert, ScalperAlertEvent
from app.services.telegram_dispatch import enqueue_alert


def _aware(value):
    """SQLite returns naive datetimes even for timezone columns; normalize to UTC."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value

ALERT_KINDS = (
    "price_above", "price_below", "vwap_cross_up", "rsi_above", "rsi_below",
    "macd_bullish_cross", "macd_bearish_cross", "volume_spike",
    "breakout", "breakdown", "screen_match",
)
SEVERITIES = {"INFO": "NORMAL", "WARNING": "HIGH", "CRITICAL": "CRITICAL"}


def _num(value: Any) -> float | None:
    try:
        v = float(value)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def evaluate_rule(alert: ScalperAlert, snapshot: dict[str, Any]) -> tuple[bool, float | None, str]:
    """Return (triggered, observed_value, description) for one rule."""
    values = snapshot.get("values") or {}
    kind = alert.kind
    params = alert.params or {}
    ltp = _num(values.get("ltp"))
    threshold = _num(params.get("value"))

    def hit(observed: float | None, condition: str) -> tuple[bool, float | None, str]:
        return (True, observed, condition) if observed is not None else (False, None, condition)

    if kind == "price_above":
        return hit(ltp, f"price above {threshold}") if (ltp is not None and threshold is not None and ltp > threshold) else (False, ltp, f"price above {threshold}")
    if kind == "price_below":
        return hit(ltp, f"price below {threshold}") if (ltp is not None and threshold is not None and ltp < threshold) else (False, ltp, f"price below {threshold}")
    if kind == "vwap_cross_up":
        return (True, ltp, "VWAP cross-up") if values.get("vwap_cross_up") else (False, ltp, "VWAP cross-up")
    if kind == "rsi_above":
        rsi = _num(values.get("rsi"))
        return (True, rsi, f"RSI above {threshold}") if (rsi is not None and threshold is not None and rsi > threshold) else (False, rsi, f"RSI above {threshold}")
    if kind == "rsi_below":
        rsi = _num(values.get("rsi"))
        return (True, rsi, f"RSI below {threshold}") if (rsi is not None and threshold is not None and rsi < threshold) else (False, rsi, f"RSI below {threshold}")
    if kind == "macd_bullish_cross":
        return (True, _num(values.get("macd_histogram")), "MACD bullish crossover") if values.get("macd_bullish_cross") else (False, None, "MACD bullish crossover")
    if kind == "macd_bearish_cross":
        return (True, _num(values.get("macd_histogram")), "MACD bearish crossover") if values.get("macd_bearish_cross") else (False, None, "MACD bearish crossover")
    if kind == "volume_spike":
        rv = _num(values.get("relative_volume"))
        bar = threshold if threshold is not None else 2.0
        return (True, rv, f"relative volume above {bar}x") if (rv is not None and rv > bar) else (False, rv, f"relative volume above {bar}x")
    if kind == "breakout":
        ref = _num(values.get("prev_day_high")) or _num(values.get("opening_high"))
        return (True, ltp, "breakout above prior high") if (ltp is not None and ref is not None and ltp > ref) else (False, ltp, "breakout above prior high")
    if kind == "breakdown":
        ref = _num(values.get("prev_day_low")) or _num(values.get("opening_low"))
        return (True, ltp, "breakdown below prior low") if (ltp is not None and ref is not None and ltp < ref) else (False, ltp, "breakdown below prior low")
    if kind == "screen_match":
        return (True, ltp, "screening conditions satisfied") if params.get("matched") is True else (False, ltp, "screening conditions satisfied")
    return (False, None, "unsupported alert kind")


def process_alerts(
    db: Any,
    settings: Settings,
    snapshots: list[dict[str, Any]],
    *,
    user_id: str | None = None,
) -> list[dict[str, Any]]:
    """Evaluate enabled rules against fresh snapshots, deduplicate and enqueue Telegram."""
    if not snapshots:
        return []
    query = select(ScalperAlert).where(ScalperAlert.enabled.is_(True))
    if user_id:
        query = query.where(ScalperAlert.user_id == user_id)
    alerts = list(db.scalars(query).all())
    if not alerts:
        return []
    by_instrument = {s.get("instrument_id"): s for s in snapshots}
    now = utcnow()
    triggered: list[dict[str, Any]] = []

    for alert in alerts:
        if alert.instrument_id and alert.instrument_id not in by_instrument:
            continue
        candidates = [by_instrument[alert.instrument_id]] if alert.instrument_id else snapshots
        for snap in candidates:
            if snap.get("stale") or snap.get("data_status") == "unavailable":
                continue
            fired, observed, condition = evaluate_rule(alert, snap)
            if not fired:
                continue
            cooldown = max(0, int(alert.cooldown_minutes or 15))
            last_fired = _aware(alert.last_triggered_at)
            if last_fired and (now - last_fired) < timedelta(minutes=cooldown):
                continue
            # Dedupe on the same rule + 0.1% price bucket + calendar day.
            bucket = int(round((observed or 0.0) * 10)) if observed is not None else "flag"
            raw_key = f"{alert.id}:{snap.get('instrument_id')}:{bucket}:{now.date().isoformat()}"
            dedupe_key = hashlib.sha256(raw_key.encode()).hexdigest()[:64]
            if db.scalar(
                select(ScalperAlertEvent.id).where(
                    ScalperAlertEvent.alert_id == alert.id,
                    ScalperAlertEvent.dedupe_key == dedupe_key,
                )
            ):
                continue
            symbol = snap.get("ticker") or "UNKNOWN"
            exchange = snap.get("exchange") or "NSE"
            stamp = snap.get("observed_at") or now.isoformat()
            observed_text = f"{observed:.4f}" if observed is not None else "N/A"
            message = (
                f"{symbol} ({exchange}) | {alert.name}: {condition} | "
                f"observed={observed_text} | timestamp={stamp}"
            )
            event = ScalperAlertEvent(
                alert_id=alert.id,
                user_id=alert.user_id,
                dedupe_key=dedupe_key,
                observed_value=observed,
                observed_at=now,
                message=message,
                telegram_queued=False,
            )
            db.add(event)
            alert.last_triggered_at = now
            alert.last_observed_value = observed
            alert.trigger_count = int(alert.trigger_count or 0) + 1
            delivery = enqueue_alert(
                db, settings,
                user_id=alert.user_id,
                category="market",
                priority=SEVERITIES.get(str(alert.severity).upper(), "NORMAL"),
                dedup_key=f"scalper:{dedupe_key}",
                title=f"Scalper Alert: {symbol} — {alert.name}",
                body=message,
                meta={
                    "scalper": True,
                    "instrument_id": snap.get("instrument_id"),
                    "symbol": symbol,
                    "exchange": exchange,
                    "condition": condition,
                    "observed_value": observed,
                    "observed_at": stamp,
                },
                immediate=alert.severity == "CRITICAL",
            )
            event.telegram_queued = delivery is not None
            triggered.append({
                "alert_id": alert.id,
                "name": alert.name,
                "symbol": symbol,
                "exchange": exchange,
                "condition": condition,
                "observed_value": observed,
                "timestamp": stamp,
                "severity": alert.severity,
                "message": message,
                "telegram_queued": delivery is not None,
            })
    if triggered:
        db.commit()
    return triggered
