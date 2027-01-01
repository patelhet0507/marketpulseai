"""Simple, explainable market-signal engine for the Market Signals section.

Unlike the advanced Scalper score, this engine deliberately produces a small
set of beginner-friendly labels (Bullish / Bearish / Neutral / Strong Momentum
/ High Volatility / Sideways / Breakout Watch / Breakdown Watch) using a handful
of understandable indicators.

Hard rules:
- A single positive indicator can never label a stock Bullish. Several
  independent confirmations must agree.
- Missing data never becomes a signal: the result is ``Unavailable``.
- Stale data withholds the signal.
- Everything is derived from closed candles / real quotes; no look-ahead.
"""

from __future__ import annotations

from typing import Any, Sequence

from app.services.scalper.indicators import Candle

SIGNAL_LABELS = (
    "Bullish",
    "Bearish",
    "Neutral",
    "Strong Momentum",
    "High Volatility",
    "Sideways",
    "Breakout Watch",
    "Breakdown Watch",
    "Unavailable",
)

# Tone drives the UI color system (bull / bear / neutral / warn / info).
LABEL_TONE = {
    "Bullish": "bull",
    "Bearish": "bear",
    "Neutral": "neutral",
    "Strong Momentum": "bull",
    "High Volatility": "warn",
    "Sideways": "neutral",
    "Breakout Watch": "info",
    "Breakdown Watch": "bear",
    "Unavailable": "neutral",
}

LABEL_EXPLANATIONS = {
    "Bullish": "Buyers currently appear stronger: several independent signals (price vs VWAP, short-term averages, momentum and volume) agree on the upside.",
    "Bearish": "Sellers currently appear stronger: several independent signals agree that price momentum is pointing down.",
    "Neutral": "There is no strong directional confirmation right now. Positive and negative signals are mixed or too weak.",
    "Strong Momentum": "Price is moving sharply in one direction with volume and momentum confirmation. This describes strength, not a guaranteed continuation.",
    "High Volatility": "Price is moving sharply up and down. Higher volatility means larger potential moves in both directions and higher risk.",
    "Sideways": "Price is moving inside a relatively narrow range with no clear trend. It may be consolidating before its next move.",
    "Breakout Watch": "Price is approaching or crossing above an important resistance level (the previous day's high). A breakout needs volume and follow-through to be meaningful.",
    "Breakdown Watch": "Price is approaching or falling below an important support level (the previous day's low). A breakdown needs confirmation to be meaningful.",
    "Unavailable": "There is not enough fresh, real market data to calculate a reliable signal. No signal is shown rather than guessing.",
}

INDICATOR_GUIDE = [
    {"key": "rsi", "name": "RSI (Relative Strength Index)",
     "simple": "Shows whether buying or selling momentum is stronger and whether a move may be stretched. Above ~70 can look overheated; below ~30 can look oversold."},
    {"key": "vwap", "name": "VWAP (Volume Weighted Average Price)",
     "simple": "The average traded price weighted by volume. Price above VWAP generally means buyers have had the upper hand today."},
    {"key": "ema", "name": "EMA 9 / EMA 21",
     "simple": "Short-term moving averages that help identify the current direction. When the faster EMA is above the slower one, short-term trend is up."},
    {"key": "volume", "name": "Relative Volume",
     "simple": "Today's volume compared with the recent average. High volume confirms that a move has broad participation; low volume makes it less reliable."},
    {"key": "momentum", "name": "Momentum (% change)",
     "simple": "How strongly price has moved over the latest interval, expressed as a percentage."},
    {"key": "prev_levels", "name": "Previous-day High / Low",
     "simple": "The highest and lowest prices of the previous session. These often act as reference levels where breakouts or reversals happen."},
    {"key": "atr", "name": "Volatility (ATR %)",
     "simple": "Average True Range as a percentage of price. It measures how much a stock typically moves, not its direction."},
]


def _num(values: dict[str, Any], key: str) -> float | None:
    value = values.get(key)
    try:
        if value is None:
            return None
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    except (TypeError, ValueError):
        return None


def classify_signal(
    values: dict[str, Any] | None,
    *,
    stale: bool = False,
    data_status: str | None = None,
) -> dict[str, Any]:
    """Return the simple signal classification with plain-English reasons."""
    values = values or {}
    ltp = _num(values, "ltp")
    if ltp is None:
        ltp = _num(values, "last_close")
    rsi = _num(values, "rsi")
    vwap = _num(values, "vwap")
    ema9 = _num(values, "ema9")
    ema21 = _num(values, "ema21")
    ema20 = _num(values, "ema20")
    ema50 = _num(values, "ema50")
    rv = _num(values, "relative_volume")
    pct = _num(values, "pct_change")
    atr_pct = _num(values, "atr_pct")
    day_high = _num(values, "day_high")
    day_low = _num(values, "day_low")
    prev_high = _num(values, "prev_day_high")
    prev_low = _num(values, "prev_day_low")
    range_pos = _num(values, "range_position_pct")

    available_core = [ltp is not None, rsi is not None, vwap is not None, ema9 is not None and ema21 is not None]
    if stale or data_status == "unavailable" or ltp is None or sum(available_core) < 2:
        return {
            "label": "Unavailable",
            "tone": LABEL_TONE["Unavailable"],
            "confidence": None,
            "summary": LABEL_EXPLANATIONS["Unavailable"],
            "reasons": [],
            "tags": [],
            "confirmations": {"bull": 0, "bear": 0, "available": 0},
            "metrics": {
                "ltp": ltp, "pct_change": _num(values, "pct_change"), "rsi": _num(values, "rsi"),
                "vwap": _num(values, "vwap"), "ema9": _num(values, "ema9"), "ema21": _num(values, "ema21"),
                "relative_volume": _num(values, "relative_volume"), "atr_pct": _num(values, "atr_pct"),
                "range_position_pct": _num(values, "range_position_pct"),
                "prev_day_high": _num(values, "prev_day_high"), "prev_day_low": _num(values, "prev_day_low"),
            },
        }

    bull_checks: list[dict[str, str]] = []
    bear_checks: list[dict[str, str]] = []
    neutral_checks: list[dict[str, str]] = []

    def add(bucket: list[dict[str, str]], key: str, text: str) -> None:
        bucket.append({"key": key, "text": text})

    # 1) Price vs VWAP.
    if vwap and vwap > 0:
        distance = (ltp / vwap - 1.0) * 100.0
        if distance > 0.05:
            add(bull_checks, "vwap", f"Price is {distance:.2f}% above VWAP — buyers have controlled the session on a volume-weighted basis.")
        elif distance < -0.05:
            add(bear_checks, "vwap", f"Price is {abs(distance):.2f}% below VWAP — sellers have controlled the session on a volume-weighted basis.")
        else:
            add(neutral_checks, "vwap", "Price is very close to VWAP — the average traded price offers no clear edge.")

    # 2) EMA 9 vs EMA 21 (short trend).
    if ema9 and ema21 and ema21 > 0:
        ema_dist = (ema9 / ema21 - 1.0) * 100.0
        if ema_dist > 0.05:
            add(bull_checks, "ema", "The fast EMA (9) is above the slower EMA (21), so short-term trend is pointing up.")
        elif ema_dist < -0.05:
            add(bear_checks, "ema", "The fast EMA (9) is below the slower EMA (21), so short-term trend is pointing down.")
        else:
            add(neutral_checks, "ema", "EMA 9 and EMA 21 are nearly flat together — no short-term trend.")

    # 3) EMA 20 vs EMA 50 (slower trend confirmation).
    if ema20 and ema50 and ema50 > 0:
        if ema20 > ema50 * 1.001:
            add(bull_checks, "ema_trend", "EMA 20 is above EMA 50, confirming a steadier uptrend.")
        elif ema20 < ema50 * 0.999:
            add(bear_checks, "ema_trend", "EMA 20 is below EMA 50, confirming a steadier downtrend.")

    # 4) RSI momentum.
    if rsi is not None:
        if rsi >= 58:
            add(bull_checks, "rsi", f"RSI is {rsi:.0f}, showing stronger buying momentum.")
        elif rsi <= 42:
            add(bear_checks, "rsi", f"RSI is {rsi:.0f}, showing stronger selling momentum.")
        else:
            add(neutral_checks, "rsi", f"RSI is {rsi:.0f}, in the neutral zone.")

    # 5) Intraday percentage momentum.
    if pct is not None:
        if pct >= 0.4:
            add(bull_checks, "momentum", f"Price is up {pct:.2f}% over the latest interval — positive short-term momentum.")
        elif pct <= -0.4:
            add(bear_checks, "momentum", f"Price is down {abs(pct):.2f}% over the latest interval — negative short-term momentum.")

    # 6) Relative volume confirms participation (direction-agnostic).
    volume_confirms = False
    if rv is not None:
        if rv >= 1.5:
            volume_confirms = True
            add(neutral_checks, "volume", f"Volume is {rv:.1f}x the recent average — the move has strong participation.")
        elif rv <= 0.6:
            add(neutral_checks, "volume", f"Volume is only {rv:.1f}x the recent average — the move lacks participation.")

    # 7) Position inside today's range.
    if range_pos is not None:
        if range_pos >= 75:
            add(bull_checks, "range", "Price sits near the top of today's range, showing intraday strength.")
        elif range_pos <= 25:
            add(bear_checks, "range", "Price sits near the bottom of today's range, showing intraday weakness.")

    bull_n = len(bull_checks)
    bear_n = len(bear_checks)
    directional_available = bull_n + bear_n + len(neutral_checks)

    # ---- Special states (tags + possible primary label) ----
    tags: list[str] = []
    high_vol = False
    if atr_pct is not None and atr_pct >= 2.5:
        high_vol = True
    if day_high and day_low and ltp and day_high > day_low:
        day_range_pct = (day_high - day_low) / ltp * 100.0
        if day_range_pct >= 3.0:
            high_vol = True
    if high_vol:
        tags.append("High Volatility")

    if rv is not None and rv >= 2.0 and pct is not None and pct > 0:
        tags.append("Volume Expansion")

    breakout = False
    breakdown = False
    if prev_high and prev_high > 0 and ltp:
        dist_high = (prev_high - ltp) / prev_high * 100.0
        if ltp > prev_high:
            breakout = True
            add(bull_checks, "breakout", "Price has moved above the previous day's high — a breakout level.")
        elif 0.0 <= dist_high <= 0.6 and (pct or 0) > 0:
            breakout = True  # approaching resistance from below
            add(neutral_checks, "breakout_watch", f"Price is only {dist_high:.2f}% below the previous day's high — approaching resistance.")
    if prev_low and prev_low > 0 and ltp:
        dist_low = (ltp - prev_low) / prev_low * 100.0
        if ltp < prev_low:
            breakdown = True
            add(bear_checks, "breakdown", "Price has fallen below the previous day's low — a breakdown level.")
        elif 0.0 <= dist_low <= 0.6 and (pct or 0) < 0:
            breakdown = True  # approaching support from above
            add(neutral_checks, "breakdown_watch", f"Price is only {dist_low:.2f}% above the previous day's low — approaching support.")

    strong_momentum = (
        pct is not None and abs(pct) >= 2.0
        and rsi is not None and ((pct > 0 and rsi >= 60) or (pct < 0 and rsi <= 40))
        and (rv is None or rv >= 1.2)
    )

    sideways = (
        not strong_momentum
        and not breakout
        and not breakdown
        and atr_pct is not None and atr_pct < 0.9
        and (pct is None or abs(pct) < 0.6)
        and (ema9 is None or ema21 is None or abs(ema9 / ema21 - 1.0) * 100.0 < 0.15)
        and (range_pos is None or 30 <= range_pos <= 70)
    )

    # ---- Primary label selection ----
    if strong_momentum:
        label = "Strong Momentum"
        tone = "bull" if (pct or 0) > 0 else "bear"
        if (pct or 0) < 0:
            # Strong downward momentum keeps the bear tone but same label family.
            tone = "bear"
    elif breakout and (pct or 0) >= 0:
        label = "Breakout Watch"
        tone = LABEL_TONE[label]
    elif breakdown and (pct or 0) <= 0:
        label = "Breakdown Watch"
        tone = LABEL_TONE[label]
    elif sideways:
        label = "Sideways"
        tone = "neutral"
    elif high_vol and abs(pct or 0) < 1.0 and bull_n <= 2 and bear_n <= 2:
        label = "High Volatility"
        tone = "warn"
    elif bull_n >= 2 and bull_n > bear_n:
        label = "Bullish"
        tone = "bull"
    elif bear_n >= 2 and bear_n > bull_n:
        label = "Bearish"
        tone = "bear"
    else:
        label = "Neutral"
        tone = "neutral"

    # Tags for filtering even when another label is primary.
    if label == "Strong Momentum":
        tags.append("Strong Momentum")
    if breakout and label != "Breakout Watch":
        tags.append("Breakout Watch")
    if breakdown and label != "Breakdown Watch":
        tags.append("Breakdown Watch")
    if sideways and label != "Sideways":
        tags.append("Sideways")
    if label in {"Bullish", "Strong Momentum", "Breakout Watch"}:
        tags.append("Bullish")
    if label in {"Bearish", "Breakdown Watch"}:
        tags.append("Bearish")
    if abs(pct or 0) >= 0.01:
        tags.append("Positive Change" if (pct or 0) > 0 else "Negative Change")

    # ---- Confidence: agreement + participation, never a probability ----
    agreeing = max(bull_n, bear_n)
    if directional_available >= 4 and agreeing >= 4 and agreeing / max(1, directional_available) >= 0.7:
        confidence = "High"
    elif directional_available >= 3 and agreeing >= 3 and agreeing / max(1, directional_available) >= 0.6:
        confidence = "Medium"
    elif label in {"Breakout Watch", "Breakdown Watch"}:
        confidence = "Medium" if volume_confirms else "Low"
    else:
        confidence = "Low"

    reasons = bull_checks if label in {"Bullish", "Strong Momentum", "Breakout Watch"} else (
        bear_checks if label in {"Bearish", "Breakdown Watch"} else neutral_checks + bull_checks[:2] + bear_checks[:2]
    )
    # Always include the most relevant neutral context (volume/RSI) too.
    seen = {r["key"] for r in reasons}
    for item in neutral_checks:
        if item["key"] not in seen and len(reasons) < 5:
            reasons.append(item)
            seen.add(item["key"])

    return {
        "label": label,
        "tone": tone,
        "confidence": confidence,
        "summary": LABEL_EXPLANATIONS.get(label, LABEL_EXPLANATIONS["Neutral"]),
        "reasons": reasons[:6],
        "tags": sorted(set(tags)),
        "confirmations": {
            "bull": bull_n,
            "bear": bear_n,
            "neutral": len(neutral_checks),
            "available": directional_available,
            "volume_confirms": volume_confirms,
        },
        "metrics": {
            "ltp": ltp, "pct_change": pct, "rsi": rsi, "vwap": vwap,
            "ema9": ema9, "ema21": ema21, "relative_volume": rv,
            "atr_pct": atr_pct, "range_position_pct": range_pos,
            "prev_day_high": prev_high, "prev_day_low": prev_low,
        },
    }


def signal_history(
    candles: Sequence[Candle],
    series: dict[str, list[float | None]],
    *,
    lookback: int = 12,
) -> list[dict[str, Any]]:
    """Classify the last ``lookback`` closed bars using only data up to each bar.

    Indicator arrays are precomputed causally, so reading index ``i`` never
    uses future bars. Intraday quote-only fields (day high/low) are omitted.
    """
    if not candles:
        return []
    count = len(candles)
    start = max(1, count - lookback)
    out: list[dict[str, Any]] = []
    closes = [c.close for c in candles]
    for i in range(start, count):
        prev_close = closes[i - 1] if i >= 1 else None
        pct = ((closes[i] / prev_close) - 1.0) * 100.0 if prev_close else None
        values = {
            "ltp": closes[i],
            "last_close": closes[i],
            "pct_change": pct,
            "rsi": (series.get("rsi") or [None] * count)[i],
            "vwap": (series.get("vwap") or [None] * count)[i],
            "ema9": (series.get("ema9") or [None] * count)[i],
            "ema21": (series.get("ema21") or [None] * count)[i],
            "ema20": (series.get("ema20") or [None] * count)[i],
            "ema50": (series.get("ema50") or [None] * count)[i],
            "relative_volume": (series.get("relative_volume") or [None] * count)[i],
            "atr": (series.get("atr") or [None] * count)[i],
        }
        atr = values["atr"]
        values["atr_pct"] = (atr / closes[i] * 100.0) if atr and closes[i] else None
        result = classify_signal(values)
        out.append({
            "timestamp": candles[i].timestamp.isoformat(),
            "close": closes[i],
            "label": result["label"],
            "tone": result["tone"],
            "confidence": result["confidence"],
        })
    return out
