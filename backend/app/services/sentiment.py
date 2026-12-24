"""Deterministic lexicon sentiment used by the baseline model and events.

This is a transparent rule-based score, not a trained or calibrated model.
Trained models (FinBERT/DeBERTa/Qwen) register separately and produce their
own predictions.
"""

from __future__ import annotations

import re

POSITIVE = {
    "beat", "beats", "surge", "surges", "jump", "jumps", "record", "growth", "profit",
    "profits", "upgrade", "upgraded", "approval", "approved", "wins", "won", "contract",
    "expansion", "expands", "strong", "outperform", "buyback", "dividend", "raises",
    "raised", "positive", "rally", "rallies", "gain", "gains", "higher", "boost",
    "partnership", "launch", "breakthrough", "efficient", "recovery", "resilient",
}

NEGATIVE = {
    "miss", "misses", "fall", "falls", "drop", "drops", "slump", "warning", "warns",
    "downgrade", "downgraded", "investigation", "probe", "lawsuit", "fraud", "default",
    "bankruptcy", "insolvency", "loss", "losses", "weak", "underperform", "resign",
    "resigns", "resignation", "recall", "breach", "cyberattack", "hack", "penalty",
    "fine", "ban", "banned", "restriction", "tariff", "downturn", "cut", "cuts",
    "layoffs", "delay", "delayed", "suspend", "suspended", "downgrade", "negative",
}

NEGATIONS = {"not", "no", "never", "without", "fails", "failed", "denies", "denied"}

_TOKEN = re.compile(r"[a-z']+")


def score_text(text: str) -> dict:
    """Return {score, label, positives, negatives, negated}."""
    tokens = _TOKEN.findall((text or "").lower())
    positives: list[str] = []
    negatives: list[str] = []
    negated: list[str] = []
    for idx, token in enumerate(tokens):
        if token in POSITIVE or token in NEGATIVE:
            window = tokens[max(0, idx - 3): idx]
            is_negated = any(w in NEGATIONS for w in window)
            if is_negated:
                negated.append(token)
                continue
            (positives if token in POSITIVE else negatives).append(token)

    raw = len(positives) - len(negatives)
    if not tokens:
        return {"score": 0.0, "label": "neutral", "positives": [], "negatives": [], "negated": []}
    magnitude = abs(raw) / (len(tokens) ** 0.5 + 2)
    score = max(-1.0, min(1.0, raw * 0.25 + magnitude * 0.5))
    if positives and negatives and abs(raw) <= 1:
        label = "mixed"
    elif score > 0.12:
        label = "positive"
    elif score < -0.12:
        label = "negative"
    else:
        label = "neutral"
    return {
        "score": round(score, 4),
        "label": label,
        "positives": positives[:10],
        "negatives": negatives[:10],
        "negated": negated[:10],
    }
