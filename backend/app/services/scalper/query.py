"""Declarative, validated AND/OR screening queries for Scalper Mode.

Queries are pure data (allowlisted fields and operators), evaluated in Python.
No SQL fragments, arbitrary expressions or dynamic code are ever accepted.
Missing or stale observations never satisfy a condition.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Operator = Literal["gt", "gte", "lt", "lte", "eq", "between", "pct_change"]
Logic = Literal["AND", "OR"]

FUNDAMENTAL_FIELDS: dict[str, str] = {
    "market_cap_cr": "Market Capitalization (₹ Cr)",
    "profit_growth_5y": "Profit Growth (5 Years, %)",
    "sales_growth_5y": "Sales Growth (5 Years, %)",
    "avg_roe_5y": "Average ROE (5 Years, %)",
    "avg_opm_5y": "Average OPM (5 Years, %)",
    "debt_to_equity": "Debt-to-Equity",
    "promoter_holding": "Promoter Holding (%)",
    "fii_holding": "FII Holding (%)",
    "dii_holding": "DII Holding (%)",
    "peg_ratio": "PEG Ratio",
}

TECHNICAL_FIELDS: dict[str, str] = {
    "ltp": "Last Traded Price",
    "pct_change": "Price Change (%)",
    "gap_pct": "Gap vs Previous Close (%)",
    "volume": "Volume",
    "relative_volume": "Relative Volume",
    "vwap": "VWAP",
    "distance_from_vwap_pct": "Distance from VWAP (%)",
    "rsi": "RSI (14)",
    "macd": "MACD Line",
    "macd_signal": "MACD Signal",
    "macd_histogram": "MACD Histogram",
    "ema9": "EMA 9",
    "ema21": "EMA 21",
    "ema20": "EMA 20",
    "ema50": "EMA 50",
    "atr": "ATR (14)",
    "atr_pct": "ATR as % of Price",
    "bb_upper": "Bollinger Upper Band",
    "bb_lower": "Bollinger Lower Band",
    "day_high": "Day High",
    "day_low": "Day Low",
    "prev_day_high": "Previous Day High",
    "prev_day_low": "Previous Day Low",
    "distance_from_day_high_pct": "Distance from Day High (%)",
    "distance_from_day_low_pct": "Distance from Day Low (%)",
}

FLAG_FIELDS: dict[str, str] = {
    "above_vwap": "Price Above VWAP",
    "vwap_cross_up": "Price Crossing Above VWAP",
    "macd_bullish_cross": "MACD Bullish Crossover",
    "macd_bearish_cross": "MACD Bearish Crossover",
    "ema9_21_bullish_cross": "EMA 9 Crossing Above EMA 21",
    "ema20_above_ema50": "EMA 20 / EMA 50 Uptrend",
    "breakout_prev_day_high": "Breakout Above Previous-Day High",
    "breakdown_prev_day_low": "Breakdown Below Previous-Day Low",
    "opening_range_breakout": "Opening Range Breakout",
    "higher_highs_higher_lows": "Higher Highs and Higher Lows",
    "volume_spike": "Volume Spike (Relative Volume > 2)",
    "bollinger_breakout": "Bollinger Band Breakout",
}

ALL_FIELDS: dict[str, str] = {**FUNDAMENTAL_FIELDS, **TECHNICAL_FIELDS, **FLAG_FIELDS}
MAX_DEPTH = 3
MAX_CONDITIONS = 50


class Condition(BaseModel):
    field: str
    op: Operator = "gt"
    value: float | list[float]
    lookback: int | None = Field(default=None, ge=2, le=200)

    @field_validator("field")
    @classmethod
    def _allowed_field(cls, value: str) -> str:
        key = value.strip().lower()
        if key not in ALL_FIELDS:
            raise ValueError(f"Unsupported screening field: {value!r}")
        return key

    @model_validator(mode="after")
    def _validate_value(self) -> "Condition":
        if self.op == "between":
            if not isinstance(self.value, list) or len(self.value) != 2:
                raise ValueError("'between' requires a two-number [min, max] value")
            if self.value[0] > self.value[1]:
                raise ValueError("'between' min must be <= max")
        elif isinstance(self.value, list):
            raise ValueError("Only 'between' accepts a list value")
        return self


class QueryNode(BaseModel):
    op: Logic = "AND"
    conditions: list[Condition] = Field(default_factory=list, max_length=25)
    groups: list["QueryNode"] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _non_empty(self) -> "QueryNode":
        if not self.conditions and not self.groups:
            raise ValueError("A query group must have at least one condition or subgroup")
        return self


QueryNode.model_rebuild()


class ScreenRequest(BaseModel):
    query: QueryNode
    universe: Literal["nse", "bse", "both"] = "nse"
    timeframe: Literal["1m", "3m", "5m", "15m", "30m", "1h", "1d"] = "5m"
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)
    max_instruments: int = Field(default=40, ge=1, le=100)
    search: str | None = Field(default=None, max_length=64)
    watchlist_id: str | None = None
    sort_by: str | None = None
    sort_dir: Literal["asc", "desc"] = "desc"

    @field_validator("sort_by")
    @classmethod
    def _sort_field(cls, value: str | None) -> str | None:
        if value is None:
            return None
        key = value.strip().lower()
        allowed = set(ALL_FIELDS) | {"score", "ticker", "data_status"}
        if key not in allowed:
            raise ValueError(f"Unsupported sort field: {value!r}")
        return key


def _cond(field: str, op: Operator, value: float | list[float]) -> dict[str, Any]:
    return {"field": field, "op": op, "value": value}


def _group(op: Logic, conditions: list[dict[str, Any]], groups: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"op": op, "conditions": conditions, "groups": groups or []}


FUNDAMENTAL_PRESETS: list[dict[str, Any]] = [
    {"field": "market_cap_cr", "op": "gt", "value": 4000},
    {"field": "market_cap_cr", "op": "lt", "value": 12000},
    {"field": "profit_growth_5y", "op": "gt", "value": 10},
    {"field": "sales_growth_5y", "op": "gt", "value": 10},
    {"field": "avg_roe_5y", "op": "gt", "value": 15},
    {"field": "avg_opm_5y", "op": "gt", "value": 10},
    {"field": "debt_to_equity", "op": "lt", "value": 1},
    {"field": "promoter_holding", "op": "gt", "value": 50},
    {"field": "fii_holding", "op": "gt", "value": 5},
    {"field": "dii_holding", "op": "gt", "value": 5},
    {"field": "peg_ratio", "op": "lt", "value": 1.5},
]

PRESET_STRATEGIES: list[dict[str, Any]] = [
    {
        "name": "Small/Mid Cap Quality",
        "description": "₹4,000–12,000 Cr market cap with quality profitability and low leverage.",
        "query": _group("AND", [
            _cond("market_cap_cr", "gt", 4000),
            _cond("market_cap_cr", "lt", 12000),
            _cond("avg_roe_5y", "gt", 15),
            _cond("avg_opm_5y", "gt", 10),
            _cond("debt_to_equity", "lt", 1),
        ]),
    },
    {
        "name": "High Growth",
        "description": "Double-digit 5-year profit and sales growth with reasonable PEG.",
        "query": _group("AND", [
            _cond("profit_growth_5y", "gt", 10),
            _cond("sales_growth_5y", "gt", 10),
            _cond("peg_ratio", "lt", 1.5),
        ]),
    },
    {
        "name": "Low Debt",
        "description": "Debt-to-equity below 1 with healthy promoter holding.",
        "query": _group("AND", [
            _cond("debt_to_equity", "lt", 1),
            _cond("promoter_holding", "gt", 50),
        ]),
    },
    {
        "name": "Institutional Interest",
        "description": "FII and DII holdings above 5% each.",
        "query": _group("AND", [
            _cond("fii_holding", "gt", 5),
            _cond("dii_holding", "gt", 5),
        ]),
    },
    {
        "name": "Intraday Momentum",
        "description": "Price above VWAP, RSI above 55, relative volume above 1.5x, EMA 20 > EMA 50.",
        "query": _group("AND", [
            _cond("above_vwap", "eq", 1),
            _cond("rsi", "gt", 55),
            _cond("relative_volume", "gt", 1.5),
            _cond("ema20_above_ema50", "eq", 1),
        ]),
    },
    {
        "name": "Screener.in Fundamentals (11 Conditions)",
        "description": "All 11 screenshot-inspired fundamental presets combined with AND.",
        "query": _group("AND", [_cond(c["field"], c["op"], c["value"]) for c in FUNDAMENTAL_PRESETS]),
    },
]


def count_conditions(node: QueryNode, depth: int = 1) -> int:
    if depth > MAX_DEPTH:
        raise ValueError(f"Query nesting exceeds maximum depth {MAX_DEPTH}")
    total = len(node.conditions)
    for child in node.groups:
        total += count_conditions(child, depth + 1)
    if total > MAX_CONDITIONS:
        raise ValueError(f"Query exceeds maximum {MAX_CONDITIONS} conditions")
    return total


def _compare(op: str, observed: float, target: float, upper: float | None = None) -> bool:
    if op == "gt":
        return observed > target
    if op == "gte":
        return observed >= target
    if op == "lt":
        return observed < target
    if op == "lte":
        return observed <= target
    if op == "eq":
        return abs(observed - target) < 1e-9
    if op == "between" and upper is not None:
        return target <= observed <= upper
    return False


def evaluate_condition(
    cond: Condition,
    values: dict[str, float | None],
    *,
    series: dict[str, list[float | None]] | None = None,
    stale: bool = False,
) -> dict[str, Any]:
    base = {
        "field": cond.field,
        "label": ALL_FIELDS[cond.field],
        "op": cond.op,
        "value": cond.value,
        "observed": values.get(cond.field),
        "status": "missing",
        "passed": False,
        "reason": "Required data unavailable; never treated as a pass",
    }
    if stale and cond.field not in FUNDAMENTAL_FIELDS:
        base["status"] = "stale"
        base["reason"] = "Market data is stale; signal withheld"
        return base
    observed = base["observed"]
    if observed is None:
        return base
    if cond.op == "pct_change":
        arr = (series or {}).get(cond.field)
        if not arr or cond.lookback is None or len(arr) <= cond.lookback:
            base["reason"] = "Insufficient history for percentage-change operator"
            return base
        prior = arr[-1 - cond.lookback]
        if prior is None or prior == 0:
            base["reason"] = "Reference bar unavailable for percentage-change operator"
            return base
        observed = ((observed / prior) - 1.0) * 100.0
        base["observed"] = observed
        passed = _compare("gt" if float(cond.value) >= 0 else "lt", observed, 0.0) and (
            observed >= float(cond.value) if float(cond.value) >= 0 else observed <= float(cond.value)
        )
        target = float(cond.value)
        base["required"] = f"absolute pct change {'>=' if target >= 0 else '<='} {abs(target)}% over {cond.lookback} bars"
    else:
        low = float(cond.value[0]) if isinstance(cond.value, list) else float(cond.value)
        high = float(cond.value[1]) if isinstance(cond.value, list) else None
        passed = _compare(cond.op, observed, low, high)
        base["required"] = f"{cond.op} {cond.value}"
    base["status"] = "pass" if passed else "fail"
    base["passed"] = bool(passed)
    base["reason"] = "Condition satisfied" if passed else "Condition not satisfied"
    return base


def evaluate_node(
    node: QueryNode,
    values: dict[str, float | None],
    *,
    series: dict[str, list[float | None]] | None = None,
    stale: bool = False,
) -> dict[str, Any]:
    count_conditions(node)
    results = [
        evaluate_condition(c, values, series=series, stale=stale)
        for c in node.conditions
    ]
    for child in node.groups:
        results.append(evaluate_node(child, values, series=series, stale=stale))
    passed = (
        all(r["passed"] for r in results)
        if node.op == "AND"
        else any(r["passed"] for r in results)
    )
    return {"op": node.op, "passed": passed, "results": results}
