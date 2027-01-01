"""Causal technical indicators for Scalper Mode.

All calculations use closed bars only; no look-ahead bias. Values that cannot
be computed from available history are ``None`` (rendered as N/A, never zero).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence


@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None

    @classmethod
    def from_row(cls, row: Any) -> "Candle":
        ts = row.timestamp
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return cls(
            timestamp=ts,
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=float(row.volume) if row.volume is not None else None,
        )


def _as_float(value: float | None) -> float | None:
    if value is None:
        return None
    try:
        v = float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def sma(values: Sequence[float], period: int) -> list[float | None]:
    if period <= 0:
        raise ValueError("period must be positive")
    out: list[float | None] = [None] * len(values)
    running = 0.0
    for i, v in enumerate(values):
        running += v
        if i >= period:
            running -= values[i - period]
        if i + 1 >= period:
            out[i] = running / period
    return out


def ema(values: Sequence[float], period: int) -> list[float | None]:
    if period <= 0:
        raise ValueError("period must be positive")
    out: list[float | None] = [None] * len(values)
    if len(values) < period:
        return out
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    k = 2.0 / (period + 1.0)
    prev = seed
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1.0 - k)
        out[i] = prev
    return out


def rsi(closes: Sequence[float], period: int = 14) -> list[float | None]:
    """Wilder's RSI; first valid value at index ``period``."""
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        gains += max(diff, 0.0)
        losses += max(-diff, 0.0)
    avg_gain = gains / period
    avg_loss = losses / period
    out[period] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    for i in range(period + 1, len(closes)):
        diff = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(diff, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-diff, 0.0)) / period
        out[i] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return out


def macd(closes: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9) -> dict[str, list[float | None]]:
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    line = [
        (f - s) if f is not None and s is not None else None
        for f, s in zip(ema_fast, ema_slow)
    ]
    valid = [v for v in line if v is not None]
    signal_line: list[float | None] = [None] * len(line)
    if len(valid) >= signal:
        sig_vals = ema(valid, signal)
        first = next(i for i, v in enumerate(line) if v is not None)
        for offset, val in enumerate(sig_vals):
            signal_line[first + offset] = val
    hist = [
        (l - s) if l is not None and s is not None else None
        for l, s in zip(line, signal_line)
    ]
    return {"macd": line, "signal": signal_line, "histogram": hist}


def vwap(candles: Sequence[Candle]) -> list[float | None]:
    out: list[float | None] = []
    cum_pv = 0.0
    cum_vol = 0.0
    for c in candles:
        vol = _as_float(c.volume)
        if vol is None or vol <= 0:
            out.append(None if not out else out[-1])
            continue
        typical = (c.high + c.low + c.close) / 3.0
        cum_pv += typical * vol
        cum_vol += vol
        out.append(cum_pv / cum_vol if cum_vol > 0 else None)
    return out


def atr(candles: Sequence[Candle], period: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(candles)
    if len(candles) <= period:
        return out
    trs = []
    for i, c in enumerate(candles):
        prev = candles[i - 1].close if i > 0 else c.close
        trs.append(max(c.high - c.low, abs(c.high - prev), abs(c.low - prev)))
    prev_atr = sum(trs[1 : period + 1]) / period
    out[period] = prev_atr
    for i in range(period + 1, len(candles)):
        prev_atr = (prev_atr * (period - 1) + trs[i]) / period
        out[i] = prev_atr
    return out


def bollinger(closes: Sequence[float], period: int = 20, std_mult: float = 2.0) -> dict[str, list[float | None]]:
    middle = sma(closes, period)
    upper: list[float | None] = [None] * len(closes)
    lower: list[float | None] = [None] * len(closes)
    for i in range(period - 1, len(closes)):
        window = closes[i - period + 1 : i + 1]
        mean = middle[i]
        if mean is None:
            continue
        variance = sum((v - mean) ** 2 for v in window) / period
        dev = math.sqrt(variance) * std_mult
        upper[i] = mean + dev
        lower[i] = mean - dev
    return {"middle": middle, "upper": upper, "lower": lower}


def relative_volume(volumes: Sequence[float | None], lookback: int = 20) -> list[float | None]:
    out: list[float | None] = [None] * len(volumes)
    for i in range(len(volumes)):
        cur = _as_float(volumes[i])
        prior = [
            parsed for raw_v in volumes[max(0, i - lookback) : i]
            if (parsed := _as_float(raw_v)) is not None
        ]
        if cur is None or len(prior) < max(3, lookback // 2):
            continue
        avg = sum(prior) / len(prior)
        if avg > 0:
            out[i] = cur / avg
    return out


def compute_indicators(candles: Sequence[Candle]) -> dict[str, Any]:
    """Compute all indicator series on the supplied *closed* candle sequence."""
    closes = [c.close for c in candles]
    volumes = [c.volume for c in candles]
    macd_data = macd(closes)
    bb = bollinger(closes)
    rsi_series = rsi(closes)
    ema9 = ema(closes, 9)
    ema21 = ema(closes, 21)
    ema20 = ema(closes, 20)
    ema50 = ema(closes, 50)
    vwap_series = vwap(candles)
    atr_series = atr(candles)
    rel_vol = relative_volume(volumes)
    return {
        "count": len(candles),
        "ema9": ema9,
        "ema21": ema21,
        "ema20": ema20,
        "ema50": ema50,
        "rsi": rsi_series,
        "macd": macd_data["macd"],
        "macd_signal": macd_data["signal"],
        "macd_histogram": macd_data["histogram"],
        "vwap": vwap_series,
        "atr": atr_series,
        "bb_upper": bb["upper"],
        "bb_middle": bb["middle"],
        "bb_lower": bb["lower"],
        "relative_volume": rel_vol,
    }


def latest_snapshot(candles: Sequence[Candle], series: dict[str, Any]) -> dict[str, Any]:
    """Extract the latest non-None indicator values and causal signal facts."""
    def last(name: str, offset: int = 0) -> float | None:
        arr = series.get(name) or []
        idx = len(arr) - 1 - offset
        if idx < 0:
            return None
        return _as_float(arr[idx])

    n = len(candles)
    if n == 0:
        return {"bars": 0}
    cur = candles[-1]
    prev = candles[-2] if n >= 2 else None
    monthly = [c for c in candles if (cur.timestamp - c.timestamp) <= timedelta(days=30)]
    period_high = max((c.high for c in monthly), default=None)
    period_low = min((c.low for c in monthly), default=None)

    # Opening range breakout uses the first 15 minutes of the latest session's bars.
    last_day = cur.timestamp.date()
    day_bars = [c for c in candles if c.timestamp.date() == last_day]
    first_15 = [c for c in day_bars if (c.timestamp - day_bars[0].timestamp) <= timedelta(minutes=15)]
    opening_high = max((c.high for c in first_15), default=None) if first_15 else None
    opening_low = min((c.low for c in first_15), default=None) if first_15 else None

    hh = bool(
        n >= 3
        and candles[-1].high > candles[-2].high > candles[-3].high
        and candles[-1].low > candles[-2].low > candles[-3].low
    )
    ll = bool(
        n >= 3
        and candles[-1].high < candles[-2].high < candles[-3].high
        and candles[-1].low < candles[-2].low < candles[-3].low
    )
    macd_cross_up = bool(
        last("macd") is not None and last("macd_signal") is not None
        and last("macd", 1) is not None and last("macd_signal", 1) is not None
        and last("macd") > last("macd_signal") and last("macd", 1) <= last("macd_signal", 1)
    )
    macd_cross_down = bool(
        last("macd") is not None and last("macd_signal") is not None
        and last("macd", 1) is not None and last("macd_signal", 1) is not None
        and last("macd") < last("macd_signal") and last("macd", 1) >= last("macd_signal", 1)
    )
    ema9_21_cross_up = bool(
        last("ema9") is not None and last("ema21") is not None
        and last("ema9", 1) is not None and last("ema21", 1) is not None
        and last("ema9") > last("ema21") and last("ema9", 1) <= last("ema21", 1)
    )
    vwap_cross_up = bool(
        last("vwap") is not None and last("vwap", 1) is not None and prev is not None
        and prev.close <= last("vwap", 1) and cur.close > last("vwap")
    )
    pct_change = ((cur.close / prev.close) - 1.0) * 100.0 if prev and prev.close > 0 else None
    return {
        "bars": n,
        "last_close": cur.close,
        "last_timestamp": cur.timestamp.isoformat(),
        "ema9": last("ema9"),
        "ema21": last("ema21"),
        "ema20": last("ema20"),
        "ema50": last("ema50"),
        "rsi": last("rsi"),
        "macd": last("macd"),
        "macd_signal": last("macd_signal"),
        "macd_histogram": last("macd_histogram"),
        "vwap": last("vwap"),
        "atr": last("atr"),
        "bb_upper": last("bb_upper"),
        "bb_lower": last("bb_lower"),
        "relative_volume": last("relative_volume"),
        "macd_bullish_cross": macd_cross_up,
        "macd_bearish_cross": macd_cross_down,
        "ema9_21_bullish_cross": ema9_21_cross_up,
        "vwap_cross_up": vwap_cross_up,
        "higher_highs_higher_lows": hh,
        "lower_highs_lower_lows": ll,
        "period_high": period_high,
        "period_low": period_low,
        "opening_high": opening_high,
        "opening_low": opening_low,
        "pct_change": pct_change,
    }


def aggregate_candles(candles: Sequence[Candle], target_minutes: int) -> list[Candle]:
    """Aggregate finer closed candles into coarser intervals without look-ahead."""
    if target_minutes <= 0:
        raise ValueError("target_minutes must be positive")
    if target_minutes == 1:
        return list(candles)
    buckets: dict[datetime, list[Candle]] = {}
    for c in candles:
        # Align to interval boundaries in UTC (IST is a fixed +05:30 offset,
        # so UTC alignment corresponds to aligned IST boundaries).
        epoch = int(c.timestamp.timestamp())
        bucket_ts = epoch - (epoch % (target_minutes * 60))
        buckets.setdefault(datetime.fromtimestamp(bucket_ts, tz=timezone.utc), []).append(c)
    out: list[Candle] = []
    for ts in sorted(buckets):
        rows = buckets[ts]
        vols = [r.volume for r in rows if r.volume is not None]
        out.append(
            Candle(
                timestamp=ts,
                open=rows[0].open,
                high=max(r.high for r in rows),
                low=min(r.low for r in rows),
                close=rows[-1].close,
                volume=sum(vols) if vols else None,
            )
        )
    return out
