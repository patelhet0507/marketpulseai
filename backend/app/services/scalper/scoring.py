"""Explainable, research-only opportunity scoring.

Weights are configurable and each component reports its raw observation,
normalized 0-100 contribution and the reason for the score. Missing or stale
market data yields ``Insufficient Data`` and no numeric score.
"""

from __future__ import annotations

from typing import Any

DEFAULT_WEIGHTS: dict[str, float] = {
    "trend_strength": 0.20,
    "momentum": 0.18,
    "relative_volume": 0.16,
    "vwap_position": 0.16,
    "breakout_confirmation": 0.14,
    "volatility_suitability": 0.08,
    "fundamental_quality": 0.08,
}

RESEARCH_LABELS = (
    "Strong Momentum",
    "Potential Breakout",
    "Volume Expansion",
    "Weak Momentum",
    "Trend Reversal",
    "Insufficient Data",
)


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _component(
    name: str, weight: float, score: float | None, observation: str, reason: str
) -> dict[str, Any]:
    return {
        "name": name,
        "weight": round(weight, 4),
        "score": round(score, 1) if score is not None else None,
        "contribution": round(weight * score, 2) if score is not None else None,
        "observation": observation,
        "reason": reason,
    }


def compute_score(
    values: dict[str, Any],
    fundamentals: dict[str, Any] | None = None,
    weights: dict[str, float] | None = None,
    *,
    stale: bool = False,
) -> dict[str, Any]:
    """Return a 0-100 explainable score plus breakdown and neutral research label."""
    w = dict(DEFAULT_WEIGHTS)
    if weights:
        for key, value in weights.items():
            if key in w:
                try:
                    w[key] = max(0.0, min(1.0, float(value)))
                except (TypeError, ValueError):
                    continue
        total_weight = sum(w.values())
        if total_weight > 0:
            w = {k: v / total_weight for k, v in w.items()}

    if stale:
        return {
            "score": None,
            "label": "Insufficient Data",
            "stale": True,
            "reason": "Market data is stale; research score withheld",
            "weights": {k: round(v, 4) for k, v in w.items()},
            "breakdown": [
                _component(k, v, None, "stale", "No signal generated on stale data")
                for k, v in w.items()
            ],
        }

    required = ("ltp", "rsi", "relative_volume", "vwap", "pct_change")
    missing = [k for k in required if values.get(k) is None]
    if missing:
        return {
            "score": None,
            "label": "Insufficient Data",
            "stale": False,
            "reason": f"Missing required market observations: {', '.join(missing)}",
            "weights": {k: round(v, 4) for k, v in w.items()},
            "breakdown": [
                _component(k, v, None, "unavailable", "Required observation unavailable")
                for k, v in w.items()
            ],
        }

    ltp = float(values["ltp"])
    rsi = float(values["rsi"])
    rv = float(values["relative_volume"])
    vwap = float(values["vwap"])
    pct = float(values["pct_change"])
    ema20 = values.get("ema20")
    ema50 = values.get("ema50")
    atr_pct = values.get("atr_pct")
    day_high = values.get("day_high")
    day_low = values.get("day_low")
    prev_day_high = values.get("prev_day_high")
    prev_day_low = values.get("prev_day_low")

    # Trend strength: EMA alignment + proximity to day range.
    trend_parts: list[float] = []
    if ema20 is not None and ema50 is not None and ema20 and ema50:
        trend_parts.append(_clamp(50 + ((ema20 / ema50) - 1.0) * 1500))
    if day_high is not None and day_low is not None and day_high > day_low:
        pos = (ltp - day_low) / (day_high - day_low) * 100.0
        trend_parts.append(_clamp(pos))
    trend = sum(trend_parts) / len(trend_parts) if trend_parts else None
    trend_note = f"EMA20={ema20}, EMA50={ema50}, LTP={ltp}" if trend_parts else "EMA/day-range unavailable"

    # Momentum: RSI distance from 50 and intraday % change.
    momentum = _clamp(50.0 + (rsi - 50.0) * 1.5 + pct * 6.0)
    momentum_note = f"RSI={rsi:.1f}, change={pct:+.2f}%"

    # Relative volume: 1x -> 50, 3x+ -> 100.
    rel_vol = _clamp((rv - 0.5) / 2.5 * 100.0)
    rel_vol_note = f"Relative volume={rv:.2f}x"

    # VWAP position: symmetric around VWAP.
    vwap_dist = ((ltp / vwap) - 1.0) * 100.0 if vwap else 0.0
    vwap_score = _clamp(50.0 + vwap_dist * 12.0)
    vwap_note = f"LTP={ltp}, VWAP={vwap:.2f}, distance={vwap_dist:+.2f}%"

    # Breakout confirmation: above prior day high / above opening high / higher highs.
    breakout_signals: list[float] = []
    if prev_day_high is not None and prev_day_high > 0:
        breakout_signals.append(90.0 if ltp > prev_day_high else (35.0 if ltp > prev_day_high * 0.99 else 20.0))
    if values.get("opening_high"):
        breakout_signals.append(85.0 if ltp > float(values["opening_high"]) else 25.0)
    if values.get("higher_highs_higher_lows"):
        breakout_signals.append(80.0)
    if values.get("macd_bullish_cross") or values.get("ema9_21_bullish_cross"):
        breakout_signals.append(75.0)
    breakout = sum(breakout_signals) / len(breakout_signals) if breakout_signals else None
    breakout_note = (
        f"prev_day_high={prev_day_high}, opening_high={values.get('opening_high')}, "
        f"higher_highs={values.get('higher_highs_higher_lows')}"
        if breakout_signals else "Breakout references unavailable"
    )

    # Volatility suitability: moderate ATR% (0.4%-3%) scores highest.
    vol_score = None
    if atr_pct is not None:
        if atr_pct <= 0.3:
            vol_score = 30.0
        elif atr_pct <= 3.0:
            vol_score = 100.0 - abs(atr_pct - 1.2) * 20.0
        else:
            vol_score = max(10.0, 100.0 - (atr_pct - 3.0) * 25.0)
        vol_score = _clamp(vol_score)
    vol_note = f"ATR%={atr_pct:.2f}" if atr_pct is not None else "ATR unavailable"

    # Fundamental quality: only when operator-supplied dataset provides ROE, OPM and debt.
    fund_score = None
    fund_notes: list[str] = []
    if fundamentals:
        roe = fundamentals.get("avg_roe_5y")
        opm = fundamentals.get("avg_opm_5y")
        de = fundamentals.get("debt_to_equity")
        parts = []
        if roe is not None:
            parts.append(_clamp(float(roe) * 3.5))
            fund_notes.append(f"ROE={roe}")
        if opm is not None:
            parts.append(_clamp(float(opm) * 5.0))
            fund_notes.append(f"OPM={opm}")
        if de is not None:
            parts.append(_clamp(100.0 - float(de) * 45.0))
            fund_notes.append(f"D/E={de}")
        if parts:
            fund_score = sum(parts) / len(parts)
    fund_note = ", ".join(fund_notes) if fund_notes else "No operator-supplied fundamentals"

    components = [
        _component("trend_strength", w["trend_strength"], trend, trend_note,
                   "EMA alignment and intraday range position" if trend is not None else "Insufficient EMA/range history"),
        _component("momentum", w["momentum"], momentum, momentum_note, "RSI and intraday % change"),
        _component("relative_volume", w["relative_volume"], rel_vol, rel_vol_note, "Volume relative to prior bars"),
        _component("vwap_position", w["vwap_position"], vwap_score, vwap_note, "Price position relative to session VWAP"),
        _component("breakout_confirmation", w["breakout_confirmation"], breakout, breakout_note,
                   "Prior-day high, opening range and pattern confirmations" if breakout is not None else "No breakout reference available"),
        _component("volatility_suitability", w["volatility_suitability"], vol_score, vol_note,
                   "ATR as % of price (moderate volatility preferred)" if vol_score is not None else "ATR unavailable"),
        _component("fundamental_quality", w["fundamental_quality"], fund_score, fund_note,
                   "Operator-maintained fundamentals only" if fund_score is not None else "Fundamentals not supplied"),
    ]
    active = [c for c in components if c["contribution"] is not None]
    if not active:
        return {
            "score": None, "label": "Insufficient Data", "stale": False,
            "reason": "No score components available",
            "weights": {k: round(v, 4) for k, v in w.items()},
            "breakdown": components,
        }
    score = _clamp(sum(c["contribution"] for c in active) / sum(c["weight"] for c in active))

    # Neutral research labels only. Never buy/sell.
    if trend is not None and trend < 35 and rsi < 45:
        label = "Weak Momentum"
        if values.get("macd_bearish_cross") or values.get("lower_highs_lower_lows"):
            label = "Trend Reversal"
    elif breakout is not None and breakout >= 70 and rv >= 1.5:
        label = "Potential Breakout"
    elif rv >= 2.0 and pct > 0:
        label = "Volume Expansion"
    elif score >= 65 and momentum >= 55:
        label = "Strong Momentum"
    else:
        label = "Weak Momentum"

    return {
        "score": round(score, 1),
        "label": label,
        "stale": False,
        "reason": "Weighted average of available components; research-only, not a trade recommendation",
        "weights": {k: round(v, 4) for k, v in w.items()},
        "breakdown": components,
    }
