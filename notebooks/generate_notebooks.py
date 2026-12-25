"""Generate the MarketPulse AI research notebooks and synthetic sample data.

Everything the notebooks report is computed at runtime. The bundled sample
CSVs are clearly-labelled synthetic data for testing code paths when real
provider credentials or evaluated history are unavailable. They must never be
mistaken for real market data or real model performance.

Run:  python generate_notebooks.py
"""

from __future__ import annotations

import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAMPLE_DIR = HERE / "sample_data"


# ---------------------------------------------------------------------------
# Notebook helpers
# ---------------------------------------------------------------------------


def md(text: str) -> dict:
    return {
        "cell_type": "markdown",
        "metadata": {},
        "source": text.strip("\n").splitlines(keepends=True),
    }


def code(text: str) -> dict:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": text.strip("\n").splitlines(keepends=True),
    }


def notebook(cells: list[dict]) -> dict:
    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11"},
            "colab": {"provenance": []},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def write_notebook(filename: str, cells: list[dict]) -> None:
    path = HERE / filename
    path.write_text(json.dumps(notebook(cells), indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {path}")


# ---------------------------------------------------------------------------
# Shared setup cell used by notebooks 01-08 and 10
# ---------------------------------------------------------------------------

COMMON = r'''
# ===== Shared setup - run this cell first =====
import json, math, os, re, time, warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
pd.set_option("display.max_columns", 50)
pd.set_option("display.width", 160)
RANDOM_STATE = 42

def _colab_secret(name):
    # Colab Secrets first (userdata), then env var - secrets do NOT auto-populate os.environ,
    # and a stale env value must never shadow the current secret.
    try:
        from google.colab import userdata
        value = (userdata.get(name) or "").strip()
        if value:
            return value
    except Exception:
        pass
    return os.environ.get(name, "").strip()

API_URL = (_colab_secret("MARKETPULSE_API_URL") or "http://localhost:8000/api").rstrip("/")
API_KEY = _colab_secret("MARKETPULSE_API_KEY")              # app key: read endpoints
EXPERIMENT_TOKEN = _colab_secret("MARKETPULSE_TOKEN")       # worker token: /ml endpoints
os.environ["MARKETPULSE_API_URL"] = API_URL
if API_KEY:
    os.environ["MARKETPULSE_API_KEY"] = API_KEY
if EXPERIMENT_TOKEN:
    os.environ["MARKETPULSE_TOKEN"] = EXPERIMENT_TOKEN

SAMPLE_DIR = Path("sample_data")
OUTPUT_DIR = Path(os.environ.get("MARKETPULSE_OUTPUT", "outputs"))
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

def in_colab():
    try:
        import google.colab  # noqa: F401
        return True
    except Exception:
        return False

if in_colab():
    try:
        from google.colab import drive
        drive.mount("/content/drive", force_remount=False)
        base = Path("/content/drive/MyDrive/MarketPulseAI")
        if (base / "sample_data").exists():
            SAMPLE_DIR = base / "sample_data"
        else:
            print("Drive sample_data not found; sample fallback will use local files or download from GitHub.")
        OUTPUT_DIR = base / "outputs"
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        print("Drive mount skipped:", exc)

import requests

def _headers(auth):
    if auth == "app" and API_KEY:
        return {"X-API-Key": API_KEY}
    if auth == "worker" and EXPERIMENT_TOKEN:
        return {"Authorization": f"Bearer {EXPERIMENT_TOKEN}"}
    return {}

def api_get(path, params=None, auth="app"):
    r = requests.get(f"{API_URL}{path}", params=params or {}, headers=_headers(auth), timeout=40)
    r.raise_for_status()
    return r.json()

def api_post(path, body=None, auth="app"):
    r = requests.post(f"{API_URL}{path}", json=body or {}, headers=_headers(auth), timeout=60)
    r.raise_for_status()
    return r.json()

def _sample_file(name):
    """Locate a bundled sample CSV: Drive -> local sample_data -> GitHub download (cached in outputs)."""
    candidates = [SAMPLE_DIR / name, Path("sample_data") / name, Path("/content/sample_data") / name]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    base_url = os.environ.get(
        "MARKETPULSE_SAMPLE_BASE_URL",
        "https://raw.githubusercontent.com/patelhet0507/marketpulseai/main/notebooks/sample_data",
    ).rstrip("/")
    cache_dir = OUTPUT_DIR / "sample_data"
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / name
    try:
        resp = requests.get(f"{base_url}/{name}", timeout=30)
        resp.raise_for_status()
        target.write_bytes(resp.content)
        print(f"Downloaded sample {name} from GitHub -> {target}")
        return target
    except Exception as exc:
        raise FileNotFoundError(
            f"Sample file {name} not found in {[str(c) for c in candidates]} and download from "
            f"{base_url} failed ({exc}). Upload notebooks/sample_data to Google Drive at "
            "MyDrive/MarketPulseAI/sample_data, or get real bars first (ENABLE_YAHOO_PRICES=true "
            "on the backend, then Fetch from Yahoo on a stock page, or CSV-import OHLCV)."
        ) from exc

def load_events(limit=500, include_synthetic=False):
    try:
        page = api_get("/events", {"limit": limit, "synthetic": include_synthetic})
        if page.get("items"):
            df = pd.DataFrame(page["items"])
            df["data_mode"] = "live"
            return df
        print("API returned no events; falling back to sample data.")
    except Exception as exc:
        print("Live events unavailable:", exc)
    df = pd.read_csv(_sample_file("sample_events.csv"))
    print("*** SYNTHETIC SAMPLE EVENTS in use - NOT real market data ***")
    return df

def load_prices(tickers=None):
    try:
        instruments = api_get("/instruments", {"limit": 300})
        frames = []
        for inst in instruments:
            if tickers and inst["ticker"] not in tickers:
                continue
            series = api_get(f"/instruments/{inst['id']}/prices", {"limit": 500})
            if not series.get("bars"):
                continue
            frame = pd.DataFrame(series["bars"])
            frame["ticker"] = inst["ticker"]
            frames.append(frame)
        if frames:
            combined = pd.concat(frames, ignore_index=True)
            combined["data_mode"] = "live"
            return combined
        print("API returned no price bars; falling back to sample data.")
    except Exception as exc:
        print("Live prices unavailable:", exc)
    df = pd.read_csv(_sample_file("sample_prices.csv"))
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    print("*** SYNTHETIC SAMPLE PRICES in use - NOT real market data ***")
    return df

def _forward_return(prices, ticker, when, horizon):
    series = prices[prices["ticker"] == ticker].sort_values("timestamp").reset_index(drop=True)
    if series.empty:
        return np.nan
    eligible = series.index[series["timestamp"] <= when]
    if len(eligible) == 0:
        return np.nan
    ref = eligible[-1]
    if ref + horizon >= len(series):
        return np.nan
    base = series.loc[ref, "close"]
    return series.loc[ref + horizon, "close"] / base - 1 if base else np.nan

def _label_events(events, prices, horizon):
    events = events.copy()
    prices = prices.copy()
    events["published_at"] = pd.to_datetime(events["published_at"], utc=True)
    prices["timestamp"] = pd.to_datetime(prices["timestamp"], utc=True)
    events = events.drop_duplicates(subset=["headline"]).copy()

    def first_ticker(row):
        entities = row.get("entities")
        if isinstance(entities, list) and entities:
            return entities[0].get("ticker")
        return row.get("ticker")

    events["ticker"] = events.apply(first_ticker, axis=1)
    events = events.dropna(subset=["ticker"]).reset_index(drop=True)
    for h in (1, 3, 5):
        events[f"ret_{h}d"] = [
            _forward_return(prices, t, w, h) for t, w in zip(events["ticker"], events["published_at"])
        ]

    def label(value):
        if pd.isna(value):
            return None
        if value > 0.005:
            return "bullish"
        if value < -0.005:
            return "bearish"
        return "neutral"

    events[f"label_{horizon}d"] = events[f"ret_{horizon}d"].apply(label)
    dataset = events.dropna(subset=[f"label_{horizon}d"]).reset_index(drop=True)
    summary = dataset["summary"].fillna("") if "summary" in dataset.columns else ""
    dataset["text"] = (dataset["headline"].fillna("") + ". " + summary).str.slice(0, 2000)
    return dataset

def build_dataset(horizon=3, limit=500):
    events = load_events(limit=limit)
    prices = load_prices()
    dataset = _label_events(events, prices, horizon)
    if len(dataset) >= 30:
        return dataset, prices
    # Fresh databases legitimately have too few labeled rows (today's events
    # have no +horizon future bars yet). Fall back loudly to the synthetic
    # sample so the pipeline can be validated; never silently.
    print(f"*** LIVE LABELED ROWS TOO FEW ({len(dataset)} < 30) - falling back to SYNTHETIC sample dataset for pipeline validation ***")
    sample_events = pd.read_csv(_sample_file("sample_events.csv"))
    sample_prices = pd.read_csv(_sample_file("sample_prices.csv"))
    sample_prices["timestamp"] = pd.to_datetime(sample_prices["timestamp"], utc=True)
    sample_dataset = _label_events(sample_events, sample_prices, horizon)
    print(f"sample dataset rows: {len(sample_dataset)} (SYNTHETIC - not real market data)")
    return sample_dataset, sample_prices

def market_features_at(prices, ticker, when, window=20):
    series = prices[prices["ticker"] == ticker].sort_values("timestamp")
    past = series[series["timestamp"] <= when].tail(window)
    if len(past) < 6:
        return {"mom_5d": np.nan, "vol_20d": np.nan}
    closes = past["close"].to_numpy()
    returns = np.diff(closes) / closes[:-1]
    return {
        "mom_5d": float(closes[-1] / closes[-6] - 1),
        "vol_20d": float(np.std(returns) * np.sqrt(252)),
    }

def chronological_split(df, train=0.70, val=0.15, embargo_days=5, time_col="published_at"):
    df = df.sort_values(time_col).reset_index(drop=True)
    if len(df) < 6:
        raise ValueError("Need at least 6 rows for a chronological split")
    n = len(df)
    cut1 = max(1, int(n * train))
    cut2 = max(cut1 + 1, int(n * (train + val)))
    t1 = pd.to_datetime(df.loc[min(cut1, n - 1), time_col])
    t2 = pd.to_datetime(df.loc[min(cut2, n - 1), time_col])
    times = pd.to_datetime(df[time_col])
    train_df = df[times < t1]
    val_df = df[(times >= t1 + pd.Timedelta(days=embargo_days)) & (times < t2)]
    test_df = df[times >= t2 + pd.Timedelta(days=embargo_days)]
    return train_df, val_df, test_df

def brier_multiclass(y_true, proba, classes):
    proba = np.asarray(proba)
    total = 0.0
    for actual, row in zip(y_true, proba):
        for idx, cls in enumerate(classes):
            target = 1.0 if actual == cls else 0.0
            total += (row[idx] - target) ** 2
    return float(total / (len(y_true) * len(classes)))

def classification_metrics(y_true, y_pred, y_proba=None, classes=None):
    from sklearn.metrics import accuracy_score, balanced_accuracy_score, confusion_matrix, f1_score, precision_score, recall_score
    y_true, y_pred = list(y_true), list(y_pred)
    out = {
        "n": len(y_true),
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
        "precision_macro": float(precision_score(y_true, y_pred, average="macro", zero_division=0)),
        "recall_macro": float(recall_score(y_true, y_pred, average="macro", zero_division=0)),
        "f1_macro": float(f1_score(y_true, y_pred, average="macro", zero_division=0)),
        "labels": list(classes) if classes is not None else sorted(set(y_true) | set(y_pred)),
    }
    out["confusion_matrix"] = confusion_matrix(y_true, y_pred, labels=out["labels"]).tolist()
    if y_proba is not None and classes is not None:
        out["brier_multiclass"] = brier_multiclass(y_true, y_proba, list(classes))
    return out

def expected_calibration_error(y_true, proba, classes, n_bins=10):
    """Multiclass ECE: confidence-binned |accuracy - confidence|, weighted by bin mass."""
    proba = np.asarray(proba, dtype=float)
    if proba.size == 0 or len(y_true) == 0:
        return float("nan")
    classes = list(classes)
    row_sums = proba.sum(axis=1, keepdims=True)
    row_sums[row_sums == 0] = 1.0
    proba = proba / row_sums
    conf = proba.max(axis=1)
    pred = [classes[i] for i in proba.argmax(axis=1)]
    correct = np.array([p == t for p, t in zip(pred, y_true)], dtype=float)
    ece = 0.0
    for b in range(n_bins):
        lo, hi = b / n_bins, (b + 1) / n_bins
        mask = (conf >= lo) & (conf < hi) if b < n_bins - 1 else (conf >= lo) & (conf <= hi)
        if mask.sum():
            ece += float(mask.mean()) * abs(float(correct[mask].mean()) - float(conf[mask].mean()))
    return float(ece)

def bootstrap_accuracy_ci(y_true, y_pred, n_resamples=100, seed=42):
    """Percentile bootstrap 95% CI for accuracy (resamples test rows with replacement)."""
    y_true = np.asarray(list(y_true))
    y_pred = np.asarray(list(y_pred))
    if len(y_true) == 0:
        return [float("nan"), float("nan")]
    correct = (y_true == y_pred).astype(float)
    rng = np.random.default_rng(seed)
    accs = []
    for _ in range(int(n_resamples)):
        idx = rng.integers(0, len(correct), len(correct))
        accs.append(float(correct[idx].mean()))
    return [float(np.percentile(accs, 2.5)), float(np.percentile(accs, 97.5))]

# Dataset-facing technical features. On the prices frame the trailing returns
# are named ret_1d/ret_5d/ret_10d; attach_technical_features renames them to
# past_ret_* because the event dataset's ret_*d columns are FORWARD returns
# (the labels) and must never be overwritten or used as features.
TECHNICAL_FEATURES = [
    "RSI_14", "MACD", "MACD_signal", "MACD_histogram",
    "BB_upper", "BB_middle", "BB_lower", "BB_width",
    "SMA_5", "SMA_20", "EMA_12", "EMA_26",
    "past_ret_1d", "past_ret_5d", "past_ret_10d",
    "vol_5d", "vol_20d", "volume_ratio",
]

def add_technical_indicators(prices):
    """Trailing (no-lookahead) indicators per ticker. Timestamps parsed first."""
    df = prices.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.sort_values(["ticker", "timestamp"]).reset_index(drop=True)
    for col in ["open", "high", "low", "close", "volume"]:
        if col not in df.columns:
            df[col] = np.nan
        df[col] = pd.to_numeric(df[col], errors="coerce")

    def _compute(g):
        g = g.sort_values("timestamp").copy()
        close = g["close"]
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = (-delta).clip(lower=0)
        rs = gain.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / loss.ewm(
            alpha=1 / 14, adjust=False, min_periods=14
        ).mean().replace(0, np.nan)
        g["RSI_14"] = 100 - (100 / (1 + rs))
        ema12 = close.ewm(span=12, adjust=False).mean()
        ema26 = close.ewm(span=26, adjust=False).mean()
        g["EMA_12"] = ema12
        g["EMA_26"] = ema26
        macd = ema12 - ema26
        g["MACD"] = macd
        g["MACD_signal"] = macd.ewm(span=9, adjust=False).mean()
        g["MACD_histogram"] = g["MACD"] - g["MACD_signal"]
        sma20 = close.rolling(20).mean()
        std20 = close.rolling(20).std()
        g["SMA_5"] = close.rolling(5).mean()
        g["SMA_20"] = sma20
        g["BB_middle"] = sma20
        g["BB_upper"] = sma20 + 2 * std20
        g["BB_lower"] = sma20 - 2 * std20
        g["BB_width"] = (g["BB_upper"] - g["BB_lower"]) / sma20.replace(0, np.nan)
        ret = close.pct_change()
        g["ret_1d"] = ret
        g["ret_5d"] = close.pct_change(5)
        g["ret_10d"] = close.pct_change(10)
        g["vol_5d"] = ret.rolling(5).std() * np.sqrt(252)
        g["vol_20d"] = ret.rolling(20).std() * np.sqrt(252)
        g["volume_ratio"] = g["volume"] / g["volume"].rolling(20).mean().replace(0, np.nan)
        return g

    parts = [_compute(g) for _, g in df.groupby("ticker", sort=False)]
    out = pd.concat(parts, ignore_index=True) if parts else df
    return out.sort_values(["ticker", "timestamp"]).reset_index(drop=True)

def attach_technical_features(dataset, prices):
    """As-of merge (last bar at/before each event) of trailing indicators."""
    ds = dataset.copy()
    ds["_orig_order"] = range(len(ds))
    ds["published_at"] = pd.to_datetime(ds["published_at"], utc=True)
    ind = add_technical_indicators(prices)
    ind = ind.rename(columns={"ret_1d": "past_ret_1d", "ret_5d": "past_ret_5d", "ret_10d": "past_ret_10d"})
    keep = ["ticker", "timestamp"] + [c for c in TECHNICAL_FEATURES if c in ind.columns]
    frames = []
    for ticker, g in ds.groupby("ticker", sort=False):
        bars = ind[ind["ticker"] == ticker][keep].sort_values("timestamp")
        if bars.empty:
            gg = g.copy()
            for c in keep[2:]:
                gg[c] = np.nan
            frames.append(gg)
            continue
        frames.append(
            pd.merge_asof(
                g.sort_values("published_at"), bars,
                left_on="published_at", right_on="timestamp",
                direction="backward", allow_exact_matches=True,
            )
        )
    out = pd.concat(frames, ignore_index=True) if frames else ds
    return out.sort_values("_orig_order").drop(columns=["_orig_order"]).reset_index(drop=True)

def add_text_features(dataset, text_col="text", vectorizer=None, max_features=100):
    """TF-IDF features. Fit on the passed frame (train split) or transform with a fitted vectorizer."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    if text_col in dataset.columns:
        texts = dataset[text_col].fillna("").astype(str)
    else:
        texts = pd.Series([""] * len(dataset), index=dataset.index)
    if vectorizer is None:
        vectorizer = TfidfVectorizer(
            max_features=max_features, stop_words="english",
            ngram_range=(1, 2), sublinear_tf=True,
        )
        matrix = vectorizer.fit_transform(texts)
    else:
        matrix = vectorizer.transform(texts)
    names = [f"tfidf_{i:03d}" for i in range(matrix.shape[1])]
    return pd.DataFrame(matrix.toarray(), columns=names, index=dataset.index), vectorizer

POSITIVE_WORDS = {"beat", "beats", "surge", "jump", "record", "growth", "profit", "upgrade", "approval", "wins", "strong", "buyback", "dividend", "gain", "higher", "launch"}
NEGATIVE_WORDS = {"miss", "fall", "drop", "slump", "warning", "downgrade", "investigation", "lawsuit", "fraud", "default", "bankruptcy", "loss", "weak", "resign", "recall", "breach", "cut", "penalty", "ban"}

def lexicon_sentiment_score(text):
    """Numeric lexicon sentiment in [-1, 1] (0 when no matched words)."""
    words = re.findall(r"[a-z]+", str(text).lower())
    pos = sum(w in POSITIVE_WORDS for w in words)
    neg = sum(w in NEGATIVE_WORDS for w in words)
    return float((pos - neg) / max(1, pos + neg))

SENTIMENT_FEATURES = ["finbert_sentiment", "qwen_sentiment"]

def _load_sentiment_map(filename):
    path = OUTPUT_DIR / filename
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text())
    except Exception:
        return {}
    records = []
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        for key in ("scores", "records", "results"):
            if isinstance(payload.get(key), list):
                records = payload[key]
                break
    out = {}
    for rec in records:
        if not isinstance(rec, dict) or rec.get("headline") is None:
            continue
        val = rec.get("finbert_sentiment", rec.get("qwen_sentiment", rec.get("sentiment_score", rec.get("score"))))
        if val is None:
            continue
        try:
            out[str(rec["headline"])] = float(val)
        except Exception:
            pass
    return out

def attach_sentiment_scores(dataset):
    """Attach finbert_sentiment/qwen_sentiment by headline (0.0 when unavailable); returns (df, coverage)."""
    ds = dataset.copy()
    fin = _load_sentiment_map("04_sentiment_scores.json")
    qwen = _load_sentiment_map("05_sentiment_scores.json")
    if "headline" in ds.columns:
        ds["finbert_sentiment"] = ds["headline"].astype(str).map(fin).fillna(0.0)
        ds["qwen_sentiment"] = ds["headline"].astype(str).map(qwen).fillna(0.0)
    else:
        ds["finbert_sentiment"] = 0.0
        ds["qwen_sentiment"] = 0.0
    coverage = {
        "finbert_nonzero": int((ds["finbert_sentiment"] != 0).sum()),
        "qwen_nonzero": int((ds["qwen_sentiment"] != 0).sum()),
        "rows": int(len(ds)),
    }
    return ds, coverage

def load_enhanced_dataset(prices=None):
    """Notebook 02 enhanced CSV if present, else rebuild technical+sentiment features in memory."""
    built_dataset, built_prices = build_dataset(horizon=3)
    prices = prices if prices is not None else built_prices
    enhanced_path = OUTPUT_DIR / "prepared_dataset_enhanced.csv"
    if enhanced_path.exists():
        try:
            enh = pd.read_csv(enhanced_path)
            enh["published_at"] = pd.to_datetime(enh["published_at"], utc=True)
            if len(enh) >= 30 and {"headline", "text", "label_3d"}.issubset(enh.columns):
                print("loaded enhanced dataset from notebook 02:", enhanced_path, len(enh), "rows")
                enh, _coverage = attach_sentiment_scores(enh)
                return enh, prices
        except Exception as exc:
            print("enhanced dataset load failed, rebuilding features:", exc)
    ds = attach_technical_features(built_dataset, prices)
    ds, _coverage = attach_sentiment_scores(ds)
    return ds, prices

def save_result(name, payload):
    path = OUTPUT_DIR / f"{name}.json"
    path.write_text(json.dumps(payload, indent=2, default=str))
    print("saved", path)
    return path

print("API:", API_URL)
print("read key set:", bool(API_KEY), "| worker token set:", bool(EXPERIMENT_TOKEN))
print("output dir:", OUTPUT_DIR.resolve())
'''

WARN_SAMPLE = r'''
if "data_mode" in globals().get("dataset", pd.DataFrame()).columns:
    modes = sorted(set(dataset["data_mode"]))
    if any("synthetic" in str(m).lower() or m == "demo" for m in modes):
        print("=" * 78)
        print("WARNING: SYNTHETIC SAMPLE DATA. Metrics below test the code path only.")
        print("They are NOT evidence of real model performance or profitability.")
        print("=" * 78)
'''


# ---------------------------------------------------------------------------
# Notebooks
# ---------------------------------------------------------------------------


def nb_00() -> list[dict]:
    return [
        md("""
# 00 - Environment & connectivity
MarketPulse AI research worker bootstrap.

This notebook checks the Python/Colab environment, optionally mounts Google Drive,
authenticates against the FastAPI backend with an **experiment token**, and validates
the Pull-based job exchange.

**Security rules**
- The experiment token is a server-side credential. Keep it in Colab Secrets or an
  environment variable. Never paste it into the frontend, a public notebook, or an output cell.
- The PostgreSQL database is reached only through the backend API - never directly from Colab.
"""),
        code("""
# Colab already ships most of these; the install is a no-op there.
!pip -q install requests pandas python-dateutil
"""),
        code("""
import getpass, json, os, platform, sys, time, uuid
from datetime import datetime, timezone

import requests

print("python:", sys.version.split()[0], "| platform:", platform.platform())

def _colab_secret(name, prompt=None):
    # Colab Secrets first (userdata), then env var - secrets do NOT auto-populate os.environ,
    # and a stale env value must never shadow the current secret.
    try:
        from google.colab import userdata
        value = (userdata.get(name) or "").strip()
        if value:
            return value
    except Exception:
        pass
    value = os.environ.get(name, "").strip()
    if value:
        return value
    return getpass.getpass(prompt).strip() if prompt else ""

API_URL = (_colab_secret("MARKETPULSE_API_URL") or "http://localhost:8000/api").rstrip("/")
TOKEN = _colab_secret("MARKETPULSE_TOKEN", "Experiment token (hidden input): ")
os.environ["MARKETPULSE_API_URL"] = API_URL
os.environ["MARKETPULSE_TOKEN"] = TOKEN
if "localhost" in API_URL or "127.0.0.1" in API_URL:
    print("WARNING: API_URL is still localhost — set the MARKETPULSE_API_URL Colab secret "
          "(with Notebook access ON) to your deployed backend, e.g. https://<host>/api")
WORKER_ID = f"colab-{uuid.uuid4().hex[:8]}"
print("API:", API_URL, "| worker:", WORKER_ID, "| token set:", bool(TOKEN))
"""),
        code("""
# 1) Backend liveness (no auth required for /health)
response = requests.get(f"{API_URL}/health", timeout=20)
print("status", response.status_code)
print(json.dumps(response.json(), indent=2))
response.raise_for_status()
"""),
        code("""
# 2) Worker authentication: heartbeat requires a valid experiment token.
headers = {"Authorization": f"Bearer {TOKEN}"}
heartbeat = requests.post(
    f"{API_URL}/ml/heartbeat",
    json={"worker_id": WORKER_ID, "current_model": "connectivity-check", "meta": {"notebook": "00"}},
    headers=headers,
    timeout=30,
)
print("heartbeat", heartbeat.status_code)
print(json.dumps(heartbeat.json(), indent=2)[:1500])
heartbeat.raise_for_status()
"""),
        code("""
# 3) Validate the pull-based job exchange.
#    Queue a test job first from the dashboard (Colab panel -> "Queue test job") or backend CLI.
claimed = requests.get(
    f"{API_URL}/ml/jobs/next",
    params={"worker_id": WORKER_ID, "lease_seconds": 300},
    headers=headers,
    timeout=30,
)
claimed.raise_for_status()
job = claimed.json()
if job is None:
    print("No pending job. That is a valid response - the queue is empty.")
    print("Queue one from the dashboard and re-run this cell.")
else:
    print("Claimed job:", job["id"], "| kind:", job["kind"], "| attempts:", job["attempts"])
    print("Payload keys:", list(job.get("payload", {}).keys()))
    print("Lease expires:", job.get("lease_expires_at"))
    # A connectivity-only job accepts an empty result; normal jobs require predictions.
    result = requests.post(
        f"{API_URL}/ml/jobs/{job['id']}/result",
        json={
            "worker_id": WORKER_ID,
            "model_name": "connectivity-check",
            "model_version": "0.1",
            "metrics": {"note": "environment validated"},
            "predictions": [],
            "logs": "00_environment_and_connectivity.ipynb completed the exchange test",
        },
        headers=headers,
        timeout=30,
    )
    print("result", result.status_code, json.dumps(result.json(), indent=2)[:1200])
    result.raise_for_status()
"""),
        code("""
# 4) Create an experiment record (requires the worker token).
experiment = requests.post(
    f"{API_URL}/ml/experiments",
    json={
        "name": f"connectivity-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}",
        "notebook": "00_environment_and_connectivity.ipynb",
        "params": {"worker_id": WORKER_ID},
        "notes": "Environment validation run",
    },
    headers=headers,
    timeout=30,
)
print("experiment", experiment.status_code)
print(json.dumps(experiment.json(), indent=2)[:1200])
experiment.raise_for_status()
"""),
        code("""
# 5) Optional Google Drive mount for datasets and saved results.
try:
    from google.colab import drive
    drive.mount("/content/drive", force_remount=False)
    print("Drive mounted. Suggested folder: /content/drive/MyDrive/MarketPulseAI")
except Exception as exc:
    print("Not in Colab or mount declined:", exc)
"""),
        md("""
**Environment validated.** Next: `01_historical_data_collection.ipynb`.

If the heartbeat fails with 401, the token is wrong or revoked. Create a new one with
`python -m app.cli create-token --name colab --scopes ml:read,ml:write` on the backend host.
"""),
    ]


def nb_01() -> list[dict]:
    return [
        md("""
# 01 - Historical data collection
Collect events, instrument metadata and stored price bars from the backend API and save
raw datasets with their original timestamps.

Read endpoints use the **application API key** (`MARKETPULSE_API_KEY`), not the experiment
token. If the API or key is unavailable the notebook falls back to the clearly-labelled
synthetic sample data in `sample_data/`.
"""),
        code("!pip -q install requests pandas"),
        code(COMMON),
        code("""
RUN_STAMP = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
RAW_DIR = OUTPUT_DIR / "raw" / RUN_STAMP
RAW_DIR.mkdir(parents=True, exist_ok=True)

instruments = None
try:
    instruments = pd.DataFrame(api_get("/instruments", {"limit": 300}))
    print("instruments from API:", len(instruments))
except Exception as exc:
    print("Instrument API unavailable:", exc)

events = load_events(limit=500)
prices = load_prices()
print("events:", len(events), "| price bars:", len(prices))
print("event data mode(s):", sorted(set(events.get("data_mode", ["unknown"]))) if "data_mode" in events else "unknown")
"""),
        code("""
# Preserve timestamps exactly as received; parse copies for analysis only.
events_raw = events.copy()
prices_raw = prices.copy()

if "published_at" in events_raw:
    parsed = pd.to_datetime(events_raw["published_at"], utc=True, errors="coerce")
    print("naive/aware check: all parsed UTC aware ->", bool(parsed.dt.tz is not None))
    print("original timestamp columns kept:", [c for c in events_raw.columns if "time" in c or "published" in c])
if "timestamp" in prices_raw:
    pd.to_datetime(prices_raw["timestamp"], utc=True, errors="coerce")

# Save raw copies without transforming values.
events_raw.to_csv(RAW_DIR / "events_raw.csv", index=False)
prices_raw.to_csv(RAW_DIR / "prices_raw.csv", index=False)
if instruments is not None:
    instruments.to_csv(RAW_DIR / "instruments_raw.csv", index=False)
print("saved raw files to", RAW_DIR)
"""),
        code("""
# Official filings: SEC EDGAR items arrive as events whose source is the SEC connector.
if "source_name" in events.columns:
    filings = events[events["source_name"].fillna("").str.contains("SEC EDGAR", case=False)]
    filings.to_csv(RAW_DIR / "official_filings.csv", index=False)
    print("official filing events:", len(filings))
else:
    print("source_name column unavailable; no filings split.")
"""),
        code("""
summary = {
    "run_stamp": RUN_STAMP,
    "events": int(len(events)),
    "price_bars": int(len(prices)),
    "instruments": int(len(instruments)) if instruments is not None else None,
    "data_mode": sorted(set(events["data_mode"])) if "data_mode" in events else ["unknown"],
    "saved_to": str(RAW_DIR),
    "warning": "Sample rows are synthetic and must never be used as real market history.",
}
print(json.dumps(summary, indent=2))
save_result("01_collection_summary", summary)
"""),
        md("""
Raw data saved. Next: `02_dataset_preparation.ipynb`.

Notes on quotas and reliability: see `docs/DATA_SOURCES_AND_QUOTAS.md`. Delayed sources are
never treated as real-time, and price data from unofficial endpoints is labelled as such.
"""),
    ]


def nb_02() -> list[dict]:
    return [
        md("""
# 02 - Dataset preparation
Clean events, remove duplicates, map tickers, compute forward price reactions, create
labels and split chronologically with an embargo. Then build the enhanced feature set:
trailing technical indicators as-of merged onto each event (before splitting) and
TF-IDF text features fitted on the train split only. The enhanced dataset and feature
names are saved to `outputs/` for notebooks 06-08.

If the API is unavailable, the synthetic sample dataset is used with a loud warning.
"""),
        code("!pip -q install pandas scikit-learn requests"),
        code(COMMON),
        code("""
dataset, prices = build_dataset(horizon=3, limit=500)
print("dataset rows:", len(dataset))
display_cols = [c for c in ["published_at", "headline", "ticker", "event_category", "label_3d", "ret_3d", "data_mode"] if c in dataset.columns]
display(dataset[display_cols].head(10))
print("\\nclass balance (3d):")
print(dataset["label_3d"].value_counts(dropna=False))
"""),
        code(WARN_SAMPLE),
        code("""
# Cleaning
before = len(dataset)
dataset = dataset.dropna(subset=["label_3d", "text"]).copy()
dataset["text"] = dataset["text"].astype(str).str.strip()
dataset = dataset[dataset["text"].str.len() > 10]
dataset["content_key"] = dataset["headline"].fillna("").str.lower().str.replace(r"\\s+", " ", regex=True)
dataset = dataset.drop_duplicates(subset=["content_key"]).reset_index(drop=True)
print(f"kept {len(dataset)} of {before} rows after cleaning/deduplication")

# Ticker mapping validation: only keep tickers that have price history.
known_tickers = set(prices["ticker"].unique())
unmapped = dataset[~dataset["ticker"].isin(known_tickers)]
print("events with ticker but no price history (kept, labels may be missing):", len(unmapped))
print("tickers:", sorted(dataset["ticker"].unique()))
"""),
        code("""
# Technical indicators: trailing-only features from prices, as-of merged onto each
# event (last bar at/before published_at) BEFORE splitting. Trailing indicators use
# no future bars, so merging before the split cannot leak the future.
# Note the rename in attach_technical_features: past_ret_* are trailing returns,
# while this dataset's ret_*d columns are FORWARD returns (the labels) - never features.
dataset["published_at"] = pd.to_datetime(dataset["published_at"], utc=True)
prices["timestamp"] = pd.to_datetime(prices["timestamp"], utc=True)
dataset = attach_technical_features(dataset, prices)
present_tech = [c for c in TECHNICAL_FEATURES if c in dataset.columns]
print("technical features merged:", present_tech)
print("non-null rate per technical feature:")
print(dataset[present_tech].notna().mean().round(2).to_dict())
"""),
        code("""
# Chronological split with embargo. All records of one event stay together by construction
# (one row per event after deduplication).
train, val, test = chronological_split(dataset, train=0.70, val=0.15, embargo_days=5)
print("train/val/test:", len(train), len(val), len(test))

# Leakage assertions
assert pd.to_datetime(train["published_at"]).max() < pd.to_datetime(val["published_at"]).min(), "train/val overlap"
assert pd.to_datetime(val["published_at"]).max() < pd.to_datetime(test["published_at"]).min(), "val/test overlap"
assert not set(train["headline"]) & set(test["headline"]), "duplicate headline across train/test"
print("leakage checks passed: chronological order, no shared headlines, embargo respected")
"""),
        code("""
# TF-IDF text features: fit on TRAIN only (no vocabulary/IDF leakage from val/test),
# then transform val/test. Saved with feature names for notebooks 06-08.
tfidf_train, vectorizer = add_text_features(train, text_col="text", max_features=100)
tfidf_val, _ = add_text_features(val, text_col="text", vectorizer=vectorizer)
tfidf_test, _ = add_text_features(test, text_col="text", vectorizer=vectorizer)

def _with_tfidf(frame, feats):
    out = frame.copy().drop(columns=[c for c in feats.columns if c in frame.columns])
    return pd.concat([out.reset_index(drop=True), feats.reset_index(drop=True)], axis=1)

enhanced = pd.concat([_with_tfidf(train, tfidf_train), _with_tfidf(val, tfidf_val), _with_tfidf(test, tfidf_test)])
enhanced = enhanced.sort_values("published_at").reset_index(drop=True)
tfidf_cols = list(tfidf_train.columns)
tech_cols = [c for c in TECHNICAL_FEATURES if c in enhanced.columns]
model_feature_names = tech_cols + tfidf_cols
print(f"enhanced dataset: {len(enhanced)} rows, {len(model_feature_names)} model features "
      f"({len(tech_cols)} technical + {len(tfidf_cols)} tfidf)")

# Save a portable enhanced dataset (no nested JSON columns) and split/feature metadata.
base_cols = [c for c in ["published_at", "headline", "summary", "ticker", "event_category", "sentiment", "text", "ret_1d", "ret_3d", "ret_5d", "label_3d", "data_mode"] if c in enhanced.columns]
prepared_cols = list(dict.fromkeys(base_cols + tech_cols + tfidf_cols))
prepared = enhanced[prepared_cols].copy()
for fname in ("prepared_dataset_enhanced.csv", "prepared_dataset.csv"):
    p = OUTPUT_DIR / fname
    prepared.to_csv(p, index=False)
    print("saved", p)
try:
    term_names = vectorizer.get_feature_names_out().tolist()
    idf_values = [float(x) for x in vectorizer.idf_]
except Exception:
    term_names, idf_values = [], []
save_result("02_tfidf_vectorizer", {
    "tfidf_columns": tfidf_cols,
    "terms": term_names,
    "idf": idf_values,
    "max_features": 100,
    "ngram_range": [1, 2],
    "stop_words": "english",
    "fitted_on": "train split only",
})
split_meta = {
    "train": len(train), "validation": len(val), "test": len(test),
    "train_end": str(pd.to_datetime(train["published_at"]).max()),
    "validation_end": str(pd.to_datetime(val["published_at"]).max()),
    "embargo_days": 5,
    "data_mode": sorted(set(dataset["data_mode"])) if "data_mode" in dataset else ["unknown"],
    "technical_features": tech_cols,
    "tfidf_columns": tfidf_cols,
    "n_model_features": len(model_feature_names),
    "warning": "Chronological split only; never use random splits for time-series events. Technical indicators are trailing/as-of; TF-IDF was fitted on train only. Forward ret_*d columns are labels, not features.",
}
print("saved", OUTPUT_DIR / "prepared_dataset_enhanced.csv")
save_result("02_split_metadata", split_meta)
save_result("02_feature_names", {
    "feature_names": model_feature_names,
    "technical_features": tech_cols,
    "tfidf_columns": tfidf_cols,
    "n_features": len(model_feature_names),
    "note": "Sentiment features (finbert_sentiment, qwen_sentiment) are attached in notebooks 06-08 from 04/05 outputs.",
})
"""),
        md("""
Prepared data saved. Next: `03_baseline_models.ipynb`.

Reminder: labels are 3-day forward **raw** returns here. Notebook 08 handles
benchmark-adjusted abnormal returns for evaluation; raw-return labels can be dominated
by market-wide moves.
"""),
    ]


def nb_03() -> list[dict]:
    return [
        md("""
# 03 - Baseline models
Majority class, lexicon sentiment, logistic regression and random forest on the same
chronological split. These are deliberately simple references - no deep learning yet.
"""),
        code("!pip -q install pandas scikit-learn requests"),
        code(COMMON),
        code("""
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report
from sklearn.pipeline import Pipeline

dataset, prices = build_dataset(horizon=3)
train, val, test = chronological_split(dataset)
print("train/val/test:", len(train), len(val), len(test))
print(test["label_3d"].value_counts())
"""),
        code(WARN_SAMPLE),
        code("""
POSITIVE_WORDS = {"beat", "beats", "surge", "jump", "record", "growth", "profit", "upgrade", "approval", "wins", "strong", "buyback", "dividend", "gain", "higher", "launch"}
NEGATIVE_WORDS = {"miss", "fall", "drop", "slump", "warning", "downgrade", "investigation", "lawsuit", "fraud", "default", "bankruptcy", "loss", "weak", "resign", "recall", "breach", "cut", "penalty", "ban"}

def lexicon_direction(text):
    words = re.findall(r"[a-z]+", str(text).lower())
    score = sum(w in POSITIVE_WORDS for w in words) - sum(w in NEGATIVE_WORDS for w in words)
    return "bullish" if score > 0 else "bearish" if score < 0 else "neutral"

models = {
    "majority_class": DummyClassifier(strategy="most_frequent"),
    "logistic_regression": Pipeline([
        ("tfidf", TfidfVectorizer(max_features=2000, ngram_range=(1, 2), min_df=1, sublinear_tf=True)),
        ("clf", LogisticRegression(max_iter=1500, class_weight="balanced", random_state=RANDOM_STATE)),
    ]),
    "random_forest": Pipeline([
        ("tfidf", TfidfVectorizer(max_features=1500, ngram_range=(1, 2), min_df=1, sublinear_tf=True)),
        ("clf", RandomForestClassifier(n_estimators=250, class_weight="balanced", random_state=RANDOM_STATE, n_jobs=-1)),
    ]),
}

classes = ["bearish", "neutral", "bullish"]
results = {}
for name, model in models.items():
    model.fit(train["text"], train["label_3d"])
    predicted = model.predict(test["text"])
    proba = model.predict_proba(test["text"]) if hasattr(model, "predict_proba") else None
    results[name] = classification_metrics(test["label_3d"], predicted, proba, classes)
    print(f"\\n=== {name} ===")
    print(classification_report(test["label_3d"], predicted, zero_division=0))

# Lexicon baseline
lex_pred = test["text"].apply(lexicon_direction)
results["lexicon_sentiment"] = classification_metrics(test["label_3d"], lex_pred, None, classes)
print("\\n=== lexicon_sentiment ===")
print(classification_report(test["label_3d"], lex_pred, zero_division=0))
"""),
        code("""
comparison = pd.DataFrame({name: {"accuracy": m["accuracy"], "balanced_accuracy": m["balanced_accuracy"], "f1_macro": m["f1_macro"], "brier": m.get("brier_multiclass")} for name, m in results.items()}).T
display(comparison.sort_values("balanced_accuracy", ascending=False))

payload = {
    "notebook": "03_baseline_models.ipynb",
    "horizon_days": 3,
    "results": results,
    "data_mode": sorted(set(dataset["data_mode"])) if "data_mode" in dataset else ["unknown"],
    "warning": "If data_mode is synthetic, these metrics test code only and are not real model performance.",
}
save_result("03_baseline_results", payload)
"""),
        md("""
Baselines complete. Next: `04_finbert_deberta_experiments.ipynb`.

Do not quote these numbers as market performance. Balanced accuracy on a small synthetic
sample says nothing about live trading outcomes.
"""),
    ]


def nb_04() -> list[dict]:
    return [
        md("""
# 04 - FinBERT and DeBERTa experiments
Load FinBERT for financial sentiment and compare it with the lexicon baseline. DeBERTa
fine-tuning runs only when a GPU and enough labelled rows are available.

Model licences and dataset licences must be verified on the model card before any
distribution or reuse. A sentiment score is **not** a calibrated probability of a stock
direction.
"""),
        code("!pip -q install transformers datasets torch pandas scikit-learn requests"),
        code(COMMON),
        code("""
try:
    import torch, transformers
    print("torch", torch.__version__, "| transformers", transformers.__version__)
    print("cuda available:", torch.cuda.is_available())
    if torch.cuda.is_available():
        print(torch.cuda.get_device_name(0))
except Exception as exc:
    print("torch/transformers unavailable:", exc)

dataset, prices = build_dataset(horizon=3)
train, val, test = chronological_split(dataset)
print("train/val/test:", len(train), len(val), len(test))
"""),
        code(WARN_SAMPLE),
        code("""
results = {"notebook": "04_finbert_deberta_experiments.ipynb", "data_mode": sorted(set(dataset["data_mode"])) if "data_mode" in dataset else ["unknown"]}
try:
    from transformers import pipeline
    finbert = pipeline("text-classification", model="ProsusAI/finbert", top_k=None, truncation=True, max_length=512)
    sample = test.head(100).copy()
    raw = finbert(sample["text"].tolist()[:16])  # small batch for CPU friendliness
    rows = []
    for text, scores in zip(sample["text"].head(16), raw):
        best = max(scores, key=lambda s: s["score"])
        rows.append({"text": text[:160], "finbert_label": best["label"], "finbert_score": best["score"]})
    finbert_df = pd.DataFrame(rows)
    display(finbert_df.head(10))

    mapping = {"positive": "bullish", "negative": "bearish", "neutral": "neutral"}
    finbert_df["direction"] = finbert_df["finbert_label"].str.lower().map(mapping)
    actual = sample["label_3d"].head(16).tolist()
    agreement = float(np.mean([d == a for d, a in zip(finbert_df["direction"], actual)]))
    results["finbert"] = {
        "n": 16,
        "directional_agreement_with_price_label": agreement,
        "warning": "Agreement is not accuracy or calibration. FinBERT was trained for sentiment, not returns.",
        "weights_license": "UNVERIFIED - check the ProsusAI/finbert model card",
        "training_dataset_license": "UNVERIFIED - check the model card",
    }
    print("directional agreement (small sample):", round(agreement, 4))
except Exception as exc:
    print("FinBERT unavailable; skipping honestly:", exc)
    results["finbert"] = {"error": str(exc)}
"""),
        code("""
def get_finbert_sentiment_score(text):
    \"\"\"Numeric FinBERT sentiment in [-1, +1]: P(positive) - P(negative). 0.0 if unavailable.\"\"\"
    try:
        if globals().get("finbert") is None:
            return 0.0
        out = finbert([str(text or "")], truncation=True, max_length=512)
        scores = out[0] if isinstance(out, list) and out and isinstance(out[0], list) else out
        by_label = {s["label"].lower(): float(s["score"]) for s in scores}
        return float(max(-1.0, min(1.0, by_label.get("positive", 0.0) - by_label.get("negative", 0.0))))
    except Exception:
        return 0.0

# Apply FinBERT to the FULL dataset (batched) and save numeric scores for notebook 06.
finbert_scores, finbert_labels = [], []
try:
    if globals().get("finbert") is None:
        raise RuntimeError("FinBERT pipeline unavailable")
    texts = dataset["text"].fillna("").astype(str).tolist()
    for start in range(0, len(texts), 32):
        batch = texts[start:start + 32]
        raw = finbert(batch, truncation=True, max_length=512)
        if batch and not (isinstance(raw, list) and raw and isinstance(raw[0], list)):
            raw = [raw]
        for scores in raw:
            by_label = {s["label"].lower(): float(s["score"]) for s in scores}
            finbert_scores.append(float(max(-1.0, min(1.0, by_label.get("positive", 0.0) - by_label.get("negative", 0.0)))))
            finbert_labels.append(max(scores, key=lambda s: s["score"])["label"])
        print(f"finbert scored {min(start + 32, len(texts))}/{len(texts)}")
except Exception as exc:
    print("FinBERT full-dataset scoring unavailable; saving 0.0 scores:", exc)
    finbert_scores = [0.0] * len(dataset)
    finbert_labels = ["unavailable"] * len(dataset)

dataset["finbert_sentiment"] = finbert_scores
sentiment_records = [
    {
        "headline": str(h),
        "ticker": str(t) if "ticker" in dataset.columns else "",
        "published_at": str(p),
        "finbert_sentiment": float(s),
        "finbert_label": str(lab),
    }
    for h, t, p, s, lab in zip(dataset["headline"], dataset.get("ticker", [""] * len(dataset)), dataset["published_at"], finbert_scores, finbert_labels)
]
save_result("04_sentiment_scores", sentiment_records)
results["finbert_sentiment_scores"] = {
    "n": int(len(sentiment_records)),
    "coverage_nonzero": int((dataset["finbert_sentiment"] != 0).sum()),
    "mean": float(dataset["finbert_sentiment"].mean()) if len(dataset) else 0.0,
    "file": "04_sentiment_scores.json",
    "score_definition": "P(positive) - P(negative) in [-1, 1]; sentiment is not a calibrated return probability",
}
print("saved FinBERT sentiment scores for notebook 06:", results["finbert_sentiment_scores"])
"""),
        code("""
# DeBERTa fine-tuning (guarded). Requires a GPU and enough labelled rows.
results["deberta"] = {"status": "skipped"}
try:
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, Trainer, TrainingArguments
    from datasets import Dataset as HFDataset
    from sklearn.preprocessing import LabelEncoder

    encoder = LabelEncoder().fit(train["label_3d"])
    y_train = encoder.transform(train["label_3d"])
    y_test = encoder.transform(test["label_3d"]) if test["label_3d"].isin(encoder.classes_).all() else None
    can_finetune = torch.cuda.is_available() and len(train) >= 30 and test["label_3d"].nunique() > 1
    if not can_finetune:
        reason = "requires CUDA, >=30 training rows and at least two test classes"
        print("DeBERTa fine-tune skipped:", reason)
        results["deberta"] = {"status": "skipped", "reason": reason}
    else:
        checkpoint = "microsoft/deberta-v3-base"
        tokenizer = AutoTokenizer.from_pretrained(checkpoint)
        model = AutoModelForSequenceClassification.from_pretrained(checkpoint, num_labels=len(encoder.classes_))

        def tokenize(batch):
            return tokenizer(batch["text"], truncation=True, padding="max_length", max_length=256)

        hf_train = HFDataset.from_pandas(train[["text", "label_3d"]].assign(label=y_train)).map(tokenize, batched=True)
        hf_test = HFDataset.from_pandas(test[["text", "label_3d"]].assign(label=y_test)).map(tokenize, batched=True) if y_test is not None else None
        args = TrainingArguments(
            output_dir=str(OUTPUT_DIR / "deberta_checkpoints"),
            num_train_epochs=2,
            per_device_train_batch_size=8,
            eval_strategy="no",
            save_strategy="no",
            logging_steps=10,
            learning_rate=2e-5,
            report_to=[],
        )
        trainer = Trainer(model=model, args=args, train_dataset=hf_train, processing_class=tokenizer)
        trainer.train()
        if hf_test is not None:
            predictions = trainer.predict(hf_test)
            predicted = np.argmax(predictions.predictions, axis=1)
            metrics = classification_metrics(
                encoder.inverse_transform(y_test), encoder.inverse_transform(predicted),
                np.exp(predictions.predictions) / np.exp(predictions.predictions).sum(axis=1, keepdims=True),
                list(encoder.classes_),
            )
            results["deberta"] = {
                "status": "trained",
                "checkpoint": checkpoint,
                "metrics": metrics,
                "weights_license": "UNVERIFIED - check the DeBERTa model card",
                "training_dataset_license": "Your event dataset - record its licence",
            }
            print(json.dumps(metrics, indent=2)[:1000])
except Exception as exc:
    print("DeBERTa experiment unavailable; recorded honestly:", exc)
    results["deberta"] = {"status": "error", "error": str(exc)}

save_result("04_finbert_deberta_results", results)
"""),
        md("""
Next: `05_qwen_experiments.ipynb`.

Remember: FinBERT/DeBERTa outputs are not calibrated probabilities. Calibration must be
fitted on validation data and reported with a Brier score before any probability claim.
"""),
    ]


def nb_05() -> list[dict]:
    return [
        md("""
# 05 - Qwen structured extraction
Load Qwen2.5-1.5B-Instruct, ask for a strict JSON event analysis, validate the schema and
measure structured-output quality (parse rate, required fields, category agreement).

A 1.5B model is small: expect extraction errors. We report them rather than hiding them.
"""),
        code("!pip -q install transformers torch pandas requests accelerate"),
        code(COMMON),
        code("""
try:
    import torch, transformers
    from transformers import AutoModelForCausalLM, AutoTokenizer
except Exception as exc:
    print("torch/transformers unavailable:", exc)
    torch = None
    AutoModelForCausalLM = None
    AutoTokenizer = None

MODEL_ID = "Qwen/Qwen2.5-1.5B-Instruct"
print("cuda:", torch is not None and torch.cuda.is_available())
tokenizer, model = None, None
try:
    tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
    model = AutoModelForCausalLM.from_pretrained(
        MODEL_ID,
        torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
        device_map="auto",
    )
    print("loaded", MODEL_ID)
except Exception as exc:
    print("Qwen unavailable (continuing with 0.0 sentiment scores):", exc)
"""),
        code("""
REQUIRED_FIELDS = ["event_category", "tickers_mentioned", "primary_ticker", "sentiment", "direction", "impact_category", "horizon_days", "explanation", "risk_factors", "missing_information", "confidence"]

SYSTEM = "You are a careful financial event analyst. Return ONLY a JSON object, no prose."
def prompt_for(row):
    return f'''Analyse this news event for the listed company.
Company: {row.get('ticker')}
Headline: {row.get('headline')}
Summary: {str(row.get('summary'))[:1200]}

Return JSON with exactly these fields:
event_category (string), tickers_mentioned (array), primary_ticker (string),
sentiment (positive|negative|neutral|mixed), direction (bullish|bearish|neutral|uncertain),
impact_category (low|medium|high|critical), horizon_days (1|3|5),
explanation (string), risk_factors (array), missing_information (array), confidence (0-1).
Do not invent facts. Use direction=uncertain when evidence is insufficient.'''

def run_qwen(row, max_new_tokens=320):
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt_for(row)}]
    chat = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = tokenizer(chat, return_tensors="pt").to(model.device)
    with torch.no_grad():
        output = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False, pad_token_id=tokenizer.eos_token_id)
    text = tokenizer.decode(output[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)
    match = re.search(r"\\{.*\\}", text, re.S)
    if not match:
        return None, text
    try:
        return json.loads(match.group(0)), text
    except json.JSONDecodeError:
        return None, text

def qwen_score_from_parsed(parsed):
    # Numeric Qwen sentiment in [-1, +1]: direction sign x confidence (sentiment fallback).
    if not parsed:
        return 0.0
    try:
        conf = float(parsed.get("confidence", 0.5))
    except Exception:
        conf = 0.5
    conf = max(0.0, min(1.0, conf))
    direction = str(parsed.get("direction") or "").lower()
    sign = {"bullish": 1.0, "bearish": -1.0}.get(direction, 0.0)
    if sign == 0.0:
        sentiment = str(parsed.get("sentiment") or "").lower()
        sign = {"positive": 1.0, "negative": -1.0}.get(sentiment, 0.0)
    return float(max(-1.0, min(1.0, sign * conf)))

dataset, prices = build_dataset(horizon=3)
sample = dataset.head(20)
records = []
for _, row in sample.iterrows():
    if model is None or tokenizer is None:
        parsed, raw_text = None, "Qwen model unavailable"
    else:
        try:
            parsed, raw_text = run_qwen(row)
        except Exception as exc:
            parsed, raw_text = None, f"Qwen generation failed: {exc}"
    records.append({
        "event_headline": row["headline"],
        "stored_category": row.get("event_category"),
        "price_label": row.get("label_3d"),
        "parsed": parsed,
        "parse_error": None if parsed else raw_text[:300],
        "qwen_sentiment": qwen_score_from_parsed(parsed),
        "qwen_direction": (parsed or {}).get("direction"),
    })
    print("done:", row["headline"][:80])

output_path = OUTPUT_DIR / "05_qwen_outputs.jsonl"
with output_path.open("w", encoding="utf-8") as handle:
    for record in records:
        handle.write(json.dumps(record, default=str) + "\\n")
print("saved", output_path)
"""),
        code("""
# Structured-output quality
parsed_records = [r for r in records if r["parsed"]]
parse_rate = len(parsed_records) / max(len(records), 1)
field_completeness = {
    field: float(np.mean([field in r["parsed"] for r in parsed_records])) if parsed_records else 0.0
    for field in REQUIRED_FIELDS
}
category_agreement = (
    float(np.mean([r["parsed"].get("event_category") == r["stored_category"] for r in parsed_records]))
    if parsed_records else None
)
direction_vs_label = (
    float(np.mean([r["parsed"].get("direction") == r["price_label"] for r in parsed_records]))
    if parsed_records else None
)
summary = {
    "notebook": "05_qwen_experiments.ipynb",
    "model": MODEL_ID,
    "samples": len(records),
    "parse_rate": parse_rate,
    "field_completeness": field_completeness,
    "category_agreement": category_agreement,
    "direction_vs_price_label_agreement": direction_vs_label,
    "warning": "Agreement is not accuracy. The model is uncalibrated and must not be presented as a probability engine.",
    "weights_license": "UNVERIFIED - check the Qwen model card",
}
print(json.dumps(summary, indent=2))
save_result("05_qwen_results", summary)
"""),
        code("""
# Numeric Qwen sentiment as a downstream feature: attach to dataset, save for notebook 06.
_score_by_headline = {r["event_headline"]: float(r.get("qwen_sentiment", 0.0)) for r in records}
_dir_by_headline = {r["event_headline"]: r.get("qwen_direction") for r in records}
if "headline" in dataset.columns:
    dataset["qwen_sentiment"] = dataset["headline"].astype(str).map(_score_by_headline).fillna(0.0)
else:
    dataset["qwen_sentiment"] = 0.0
qwen_records = [
    {
        "headline": str(h),
        "ticker": str(t) if "ticker" in dataset.columns else "",
        "published_at": str(p),
        "qwen_sentiment": float(s),
        "qwen_direction": _dir_by_headline.get(str(h)),
    }
    for h, t, p, s in zip(dataset["headline"], dataset.get("ticker", [""] * len(dataset)), dataset["published_at"], dataset["qwen_sentiment"])
    if str(h) in _score_by_headline
]
save_result("05_sentiment_scores", qwen_records)
print("saved Qwen sentiment scores for notebook 06:", {
    "n_scored": len(qwen_records),
    "coverage_nonzero": int((dataset["qwen_sentiment"] != 0).sum()),
    "file": "05_sentiment_scores.json",
    "note": "Only the first 20 events are generated-scored (CPU cost); unscored rows are 0.0, not neutral evidence.",
})
summary["qwen_sentiment_coverage"] = {"n_scored": len(qwen_records), "file": "05_sentiment_scores.json"}
"""),
        md("""
Next: `06_xgboost_market_prediction.ipynb`.

Structured extraction quality is measured by parse rate and field completeness. Never
silently "fix" malformed model JSON in production.
"""),
    ]


def nb_06() -> list[dict]:
    return [
        md("""
# 06 - XGBoost market prediction (enhanced features)
Use ALL enhanced features together: technical indicators + TF-IDF from notebook 02,
FinBERT sentiment from notebook 04, Qwen sentiment from notebook 05, plus a numeric
lexicon score. Train gradient-boosted classifiers for 1/3/5-day direction plus a
return regressor, with balanced class weights, ECE + bootstrap CIs, and named
top-20 feature importances. Results saved to `06_xgboost_enhanced_results.json`.
"""),
        code("!pip -q install xgboost scikit-learn pandas requests"),
        code(COMMON),
        code("""
import scipy.sparse as sp
import xgboost as xgb
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import mean_absolute_error
from sklearn.preprocessing import LabelEncoder, StandardScaler

dataset, prices = load_enhanced_dataset()
dataset["published_at"] = pd.to_datetime(dataset["published_at"], utc=True)
dataset["lexicon_sentiment_score"] = dataset["text"].fillna("").astype(str).apply(lexicon_sentiment_score)

train, val, test = chronological_split(dataset)
print("train/val/test:", len(train), len(val), len(test))
for col in ["finbert_sentiment", "qwen_sentiment", "lexicon_sentiment_score"]:
    if col in dataset.columns:
        print(col, "nonzero:", int((dataset[col] != 0).sum()), "/", len(dataset))
tech_present = [c for c in TECHNICAL_FEATURES if c in dataset.columns]
print("technical features present:", tech_present)
if tech_present:
    print(dataset[tech_present].describe().loc[["mean", "std"]].T)
"""),
        code(WARN_SAMPLE),
        code("""
results = {"notebook": "06_xgboost_market_prediction.ipynb", "data_mode": sorted(set(dataset["data_mode"])) if "data_mode" in dataset else ["unknown"], "horizons": {}}

for horizon in (1, 3, 5):
    target = f"label_{horizon}d"
    if target not in dataset.columns:
        dataset[target] = dataset[f"ret_{horizon}d"].apply(lambda v: "bullish" if pd.notna(v) and v > 0.005 else "bearish" if pd.notna(v) and v < -0.005 else "neutral" if pd.notna(v) else None)
    subset = dataset.dropna(subset=[target]).copy()
    if len(subset) < 20:
        results["horizons"][str(horizon)] = {"error": "not enough labelled rows"}
        continue
    tr, va, te = chronological_split(subset)
    encoder = LabelEncoder().fit(tr[target])
    if len(encoder.classes_) < 2:
        results["horizons"][str(horizon)] = {"error": "single class in training data"}
        continue

    tfidf_cols = [c for c in subset.columns if c.startswith("tfidf_")]
    if tfidf_cols:
        X_tr_text = sp.csr_matrix(tr[tfidf_cols].fillna(0.0).to_numpy(dtype=float))
        X_va_text = sp.csr_matrix(va[tfidf_cols].fillna(0.0).to_numpy(dtype=float))
        X_te_text = sp.csr_matrix(te[tfidf_cols].fillna(0.0).to_numpy(dtype=float))
        text_names = list(tfidf_cols)
        tfidf_source = "notebook02_enhanced_csv (TF-IDF fitted on train split in notebook 02)"
    else:
        vectorizer = TfidfVectorizer(max_features=100, stop_words="english", ngram_range=(1, 2), sublinear_tf=True)
        X_tr_text = vectorizer.fit_transform(tr["text"].fillna("").astype(str))
        X_va_text = vectorizer.transform(va["text"].fillna("").astype(str))
        X_te_text = vectorizer.transform(te["text"].fillna("").astype(str))
        text_names = vectorizer.get_feature_names_out().tolist()
        tfidf_source = "fitted_on_train_in_notebook06 (notebook 02 enhanced CSV not found)"

    numeric_cols = [c for c in TECHNICAL_FEATURES + SENTIMENT_FEATURES + ["lexicon_sentiment_score"] if c in subset.columns]
    scaler = StandardScaler().fit(tr[numeric_cols].fillna(0.0))
    X_tr = sp.hstack([X_tr_text, sp.csr_matrix(scaler.transform(tr[numeric_cols].fillna(0.0)))]).tocsr()
    X_va = sp.hstack([X_va_text, sp.csr_matrix(scaler.transform(va[numeric_cols].fillna(0.0)))]).tocsr()
    X_te = sp.hstack([X_te_text, sp.csr_matrix(scaler.transform(te[numeric_cols].fillna(0.0)))]).tocsr()
    feature_names = list(text_names) + list(numeric_cols)

    y_tr, y_va, y_te = encoder.transform(tr[target]), encoder.transform(va[target]), encoder.transform(te[target])
    class_counts = np.bincount(y_tr, minlength=len(encoder.classes_)).astype(float)
    class_counts[class_counts == 0] = 1.0
    sample_weight_tr = len(y_tr) / (len(encoder.classes_) * class_counts[y_tr])
    scale_pos_weight = float(class_counts.max() / class_counts.min())
    classifier = xgb.XGBClassifier(
        objective="multi:softprob",
        n_estimators=200,
        max_depth=6,
        learning_rate=0.05,
        subsample=0.8,
        colsample_bytree=0.8,
        tree_method="hist",
        scale_pos_weight=scale_pos_weight,
        random_state=RANDOM_STATE,
        eval_metric="mlogloss",
        num_class=len(encoder.classes_),
    )
    classifier.fit(X_tr, y_tr, sample_weight=sample_weight_tr, eval_set=[(X_va, y_va)], verbose=False)
    proba = classifier.predict_proba(X_te)
    predicted = encoder.inverse_transform(proba.argmax(axis=1))
    metrics = classification_metrics(te[target], predicted, proba, list(encoder.classes_))
    metrics["ece"] = expected_calibration_error(te[target], proba, list(encoder.classes_))
    metrics["accuracy_ci_bootstrap_95"] = bootstrap_accuracy_ci(te[target], predicted, n_resamples=100)

    regressor = xgb.XGBRegressor(n_estimators=200, max_depth=3, learning_rate=0.05, tree_method="hist", random_state=RANDOM_STATE)
    reg_mask_tr = tr[f"ret_{horizon}d"].notna()
    reg_mask_te = te[f"ret_{horizon}d"].notna()
    mae = None
    if reg_mask_tr.sum() > 10 and reg_mask_te.sum() > 3:
        regressor.fit(X_tr[reg_mask_tr.values], tr.loc[reg_mask_tr, f"ret_{horizon}d"])
        reg_pred = regressor.predict(X_te[reg_mask_te.values])
        mae = float(mean_absolute_error(te.loc[reg_mask_te, f"ret_{horizon}d"], reg_pred))

    importance = pd.Series(classifier.feature_importances_, index=feature_names).sort_values(ascending=False)
    top20 = {str(k): float(v) for k, v in importance.head(20).items()}
    results["horizons"][str(horizon)] = {
        "metrics": metrics,
        "top_feature_importances": top20,
        "feature_names": feature_names,
        "n_features": len(feature_names),
        "tfidf_source": tfidf_source,
        "scale_pos_weight": scale_pos_weight,
        "class_counts_train": {str(c): int(n) for c, n in zip(encoder.classes_, np.bincount(y_tr, minlength=len(encoder.classes_)))},
        "mae_return_regressor": mae,
        "train_rows": len(tr), "test_rows": len(te),
    }
    print(f"horizon {horizon}d: acc={metrics['accuracy']:.3f} bal_acc={metrics['balanced_accuracy']:.3f} "
          f"f1={metrics['f1_macro']:.3f} brier={metrics.get('brier_multiclass')} ece={metrics.get('ece')} "
          f"acc_ci95={metrics.get('accuracy_ci_bootstrap_95')}")
    print("top features:", list(top20.items())[:5])
    display(importance.head(20).rename("importance").to_frame())

results["feature_names"] = globals().get("feature_names", [])
results["sentiment_coverage"] = {
    c: int((dataset[c] != 0).sum()) if c in dataset.columns else 0
    for c in SENTIMENT_FEATURES + ["lexicon_sentiment_score"]
}
print("features used:", len(results["feature_names"]))
save_result("06_xgboost_enhanced_results", results)
save_result("06_xgboost_results", results)  # backward-compatible alias
"""),
        md("""
Next: `07_ensemble_comparison.ipynb`.

XGBoost probabilities are not calibrated by default. The Brier score is reported to keep
that honest, and calibration is done in notebook 07 on validation data only.
"""),
    ]


def nb_07() -> list[dict]:
    return [
        md("""
# 07 - Ensemble comparison and calibration
Compare mean, validation-weighted and stacked ensembles, and calibrate probabilities on
the validation split only. The test split is touched once.
"""),
        code("!pip -q install pandas scikit-learn requests"),
        code(COMMON),
        code("""
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score
from sklearn.pipeline import Pipeline

dataset, prices = build_dataset(horizon=3)
train, val, test = chronological_split(dataset)
print("train/val/test:", len(train), len(val), len(test))
classes = ["bearish", "neutral", "bullish"]

def make_lr():
    return Pipeline([
        ("tfidf", TfidfVectorizer(max_features=2000, ngram_range=(1, 2), sublinear_tf=True)),
        ("clf", LogisticRegression(max_iter=1500, class_weight="balanced", random_state=RANDOM_STATE)),
    ])

def make_rf():
    return Pipeline([
        ("tfidf", TfidfVectorizer(max_features=1500, ngram_range=(1, 2), sublinear_tf=True)),
        ("clf", RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=RANDOM_STATE, n_jobs=-1)),
    ])

lr, rf = make_lr().fit(train["text"], train["label_3d"]), make_rf().fit(train["text"], train["label_3d"])
val_probs = {"lr": lr.predict_proba(val["text"]), "rf": rf.predict_proba(val["text"])}
test_probs = {"lr": lr.predict_proba(test["text"]), "rf": rf.predict_proba(test["text"])}
print("validation accuracy lr/rf:", accuracy_score(val["label_3d"], lr.predict(val["text"])), accuracy_score(val["label_3d"], rf.predict(val["text"])))
"""),
        code(WARN_SAMPLE),
        code("""
# Calibration fitted on validation only.
try:
    from sklearn.frozen import FrozenEstimator
    calibrated = CalibratedClassifierCV(FrozenEstimator(lr.named_steps["clf"]), method="isotonic")
except Exception:
    calibrated = CalibratedClassifierCV(lr.named_steps["clf"], method="isotonic", cv="prefit")
# Calibrate in TF-IDF space: reuse the fitted vectorizer.
X_val = lr.named_steps["tfidf"].transform(val["text"])
X_test = lr.named_steps["tfidf"].transform(test["text"])
calibrated.fit(X_val, val["label_3d"])
calibrated_probs = calibrated.predict_proba(X_test)

def align(proba, model_classes, target):
    aligned = np.zeros((proba.shape[0], len(target)))
    for idx, cls in enumerate(model_classes):
        if cls in target:
            aligned[:, target.index(cls)] = proba[:, idx]
    return aligned

lr_test = align(test_probs["lr"], list(lr.classes_), classes)
rf_test = align(test_probs["rf"], list(rf.classes_), classes)
cal_test = align(calibrated_probs, list(calibrated.classes_), classes)

strategies = {
    "mean_ensemble": (lr_test + rf_test) / 2,
    "weighted_ensemble": 0.6 * lr_test + 0.4 * rf_test,
    "calibrated_lr": cal_test,
}
comparison = {}
for name, probs in strategies.items():
    predicted = [classes[i] for i in probs.argmax(axis=1)]
    comparison[name] = classification_metrics(test["label_3d"], predicted, probs, classes)
    print(name, "accuracy", round(comparison[name]["accuracy"], 4), "brier", round(comparison[name]["brier_multiclass"], 4))

best = min(comparison, key=lambda name: comparison[name]["brier_multiclass"])
print("best strategy by test Brier:", best)
save_result("07_ensemble_results", {
    "notebook": "07_ensemble_comparison.ipynb",
    "comparison": comparison,
    "best_by_brier": best,
    "data_mode": sorted(set(dataset["data_mode"])) if "data_mode" in dataset else ["unknown"],
    "warning": "Model selection by test Brier is optimistic; use validation for selection in real research.",
})
"""),
        code("""
# Enhanced stacking ensemble: base probas from LR + RF (above) + XGBoost (notebook 06 recipe)
# + FinBERT/Qwen sentiment-score pseudo-probabilities, meta-learned by LogisticRegression.
# The meta-learner is fitted on the FIRST chronological half of validation; strategy
# selection and isotonic calibration use the SECOND half; test is evaluated once.
enhanced07 = {"notebook": "07_ensemble_comparison.ipynb", "status": "skipped"}
try:
    import scipy.sparse as sp
    import xgboost as xgb
    from sklearn.metrics import balanced_accuracy_score
    from sklearn.preprocessing import LabelEncoder, StandardScaler

    eds, _prices7 = load_enhanced_dataset()
    eds["lexicon_sentiment_score"] = eds["text"].fillna("").astype(str).apply(lexicon_sentiment_score)
    tr7, va7, te7 = chronological_split(eds)

    tfidf_cols7 = [c for c in eds.columns if c.startswith("tfidf_")]
    vectorizer7 = None
    if not tfidf_cols7:
        vectorizer7 = TfidfVectorizer(max_features=100, stop_words="english", ngram_range=(1, 2), sublinear_tf=True)
        vectorizer7.fit(tr7["text"].fillna("").astype(str))
        tfidf_cols7 = vectorizer7.get_feature_names_out().tolist()
    numeric7 = [c for c in TECHNICAL_FEATURES + SENTIMENT_FEATURES + ["lexicon_sentiment_score"] if c in eds.columns]
    scaler7 = StandardScaler().fit(tr7[numeric7].fillna(0.0)) if numeric7 else None

    def _xgb_matrix(frame):
        if vectorizer7 is not None:
            text_m = vectorizer7.transform(frame["text"].fillna("").astype(str))
        else:
            text_m = sp.csr_matrix(frame[tfidf_cols7].fillna(0.0).to_numpy(dtype=float))
        if scaler7 is None:
            return text_m.tocsr()
        return sp.hstack([text_m, sp.csr_matrix(scaler7.transform(frame[numeric7].fillna(0.0)))]).tocsr()

    _enc7 = LabelEncoder().fit(tr7["label_3d"])
    _counts7 = np.maximum(np.bincount(_enc7.transform(tr7["label_3d"]), minlength=len(_enc7.classes_)).astype(float), 1.0)
    _ytr7 = _enc7.transform(tr7["label_3d"])
    _w7 = len(_ytr7) / (len(_enc7.classes_) * _counts7[_ytr7])
    xgb7 = xgb.XGBClassifier(
        objective="multi:softprob", n_estimators=200, max_depth=6, learning_rate=0.05,
        subsample=0.8, colsample_bytree=0.8, tree_method="hist",
        scale_pos_weight=float(_counts7.max() / _counts7.min()),
        random_state=RANDOM_STATE, eval_metric="mlogloss", num_class=len(_enc7.classes_),
    ).fit(_xgb_matrix(tr7), _ytr7, sample_weight=_w7)

    def _score_proba(scores):
        s = np.clip(np.asarray(scores, dtype=float), -1.0, 1.0)
        mat = np.column_stack([np.maximum(-s, 0.0), 1.0 - np.abs(s), np.maximum(s, 0.0)])
        return mat / np.maximum(mat.sum(axis=1, keepdims=True), 1e-12)

    def _all_base_probs(frame, xgb_frame):
        return {
            "logistic_regression": align(lr.predict_proba(frame["text"]), list(lr.classes_), classes),
            "random_forest": align(rf.predict_proba(frame["text"]), list(rf.classes_), classes),
            "xgboost": align(xgb7.predict_proba(_xgb_matrix(xgb_frame)), list(_enc7.classes_), classes),
            "finbert": _score_proba(frame["finbert_sentiment"].fillna(0.0).to_numpy()),
            "qwen": _score_proba(frame["qwen_sentiment"].fillna(0.0).to_numpy()),
        }

    base_val = _all_base_probs(va7, va7)
    base_test = _all_base_probs(te7, te7)
    BASE_ORDER = ["logistic_regression", "random_forest", "xgboost", "finbert", "qwen"]

    def _meta_matrix(probs, frame):
        parts = [probs[k] for k in BASE_ORDER[:3]]
        parts.append(frame["finbert_sentiment"].fillna(0.0).to_numpy(dtype=float).reshape(-1, 1))
        parts.append(frame["qwen_sentiment"].fillna(0.0).to_numpy(dtype=float).reshape(-1, 1))
        return np.hstack(parts)

    meta_feature_names = [f"{m}_{c}" for m in BASE_ORDER[:3] for c in classes] + SENTIMENT_FEATURES
    y_val = va7["label_3d"].to_numpy()
    if len(va7) >= 20 and len(set(y_val)) > 1:
        _split = len(va7) // 2
        meta_idx = np.arange(_split)
        sel_idx = np.arange(_split, len(va7))
        sel_note = "meta-learner fitted on first chronological half of validation; selection + isotonic calibration on second half"
    else:
        meta_idx = np.arange(len(va7))
        sel_idx = meta_idx
        sel_note = "small validation set: meta-learner fitted on all validation data (selection/calibration estimates optimistic)"

    meta = LogisticRegression(max_iter=1000, class_weight="balanced")
    meta.fit(_meta_matrix(base_val, va7)[meta_idx], y_val[meta_idx])

    def _meta_proba(probs, frame):
        return align(meta.predict_proba(_meta_matrix(probs, frame)), list(meta.classes_), classes)

    stacking_val = _meta_proba(base_val, va7)
    stacking_test = _meta_proba(base_test, te7)

    _weights = {}
    for _name in BASE_ORDER:
        _pred_labels = [classes[i] for i in base_val[_name][meta_idx].argmax(axis=1)]
        _weights[_name] = max(float(balanced_accuracy_score(y_val[meta_idx], _pred_labels)), 0.01) ** 2
    _w_total = sum(_weights.values())
    _weights = {k: v / _w_total for k, v in _weights.items()}
    mean_val = np.mean([base_val[k] for k in BASE_ORDER], axis=0)
    mean_test = np.mean([base_test[k] for k in BASE_ORDER], axis=0)
    weighted_val = sum(_weights[k] * base_val[k] for k in BASE_ORDER)
    weighted_test = sum(_weights[k] * base_test[k] for k in BASE_ORDER)

    calibrated_stack, stacking_cal_val, stacking_cal_test = None, stacking_val.copy(), stacking_test.copy()
    calib_note = "calibration unavailable"
    try:
        if len(sel_idx) >= 10 and len(set(y_val[sel_idx])) > 1:
            try:
                from sklearn.frozen import FrozenEstimator
                calibrated_stack = CalibratedClassifierCV(FrozenEstimator(meta), method="isotonic")
            except Exception:
                calibrated_stack = CalibratedClassifierCV(meta, method="isotonic", cv="prefit")
            calibrated_stack.fit(_meta_matrix(base_val, va7)[sel_idx], y_val[sel_idx])
            stacking_cal_val = align(calibrated_stack.predict_proba(_meta_matrix(base_val, va7)), list(calibrated_stack.classes_), classes)
            stacking_cal_test = align(calibrated_stack.predict_proba(_meta_matrix(base_test, te7)), list(calibrated_stack.classes_), classes)
            calib_note = "isotonic calibration fitted on the selection half of validation"
    except Exception as exc:
        calibrated_stack = None
        calib_note = f"calibration failed ({exc}); uncalibrated stacking reported"

    _val_strategies = {"simple_mean_ensemble": mean_val, "weighted_ensemble": weighted_val, "stacking_ensemble": stacking_val}
    val_comparison = {}
    for _name, _probs in _val_strategies.items():
        _pred = [classes[i] for i in _probs[sel_idx].argmax(axis=1)]
        _m = classification_metrics(y_val[sel_idx], _pred, _probs[sel_idx], classes)
        _m["ece"] = expected_calibration_error(y_val[sel_idx], _probs[sel_idx], classes)
        val_comparison[_name] = _m
    best_name = min(val_comparison, key=lambda k: val_comparison[k]["brier_multiclass"])
    chosen_name = "stacking_calibrated" if best_name == "stacking_ensemble" and calibrated_stack is not None else best_name

    test_strategies = {
        "simple_mean_ensemble": mean_test,
        "weighted_ensemble": weighted_test,
        "stacking_ensemble": stacking_test,
        "stacking_calibrated": stacking_cal_test,
    }
    comparison = {}
    for _name, _probs in test_strategies.items():
        _pred = [classes[i] for i in _probs.argmax(axis=1)]
        _m = classification_metrics(te7["label_3d"], _pred, _probs, classes)
        _m["ece"] = expected_calibration_error(te7["label_3d"], _probs, classes)
        _m["accuracy_ci_bootstrap_95"] = bootstrap_accuracy_ci(te7["label_3d"], _pred, n_resamples=100)
        comparison[_name] = _m
        print(_name, "test acc", round(_m["accuracy"], 4), "bal_acc", round(_m["balanced_accuracy"], 4),
              "f1", round(_m["f1_macro"], 4), "brier", round(_m["brier_multiclass"], 4), "ece", round(_m["ece"], 4))

    calibrators_out = []
    if calibrated_stack is not None:
        # sklearn stores the isotonic calibrators in different places depending on
        # version: CalibratedClassifierCV.calibrators_ (older) or
        # CalibratedClassifierCV.calibrated_classifiers_ -> .calibrators (newer).
        _cc_list = list(getattr(calibrated_stack, "calibrated_classifiers_", None) or getattr(calibrated_stack, "calibrators_", None) or [])
        for _ci, _cc in enumerate(_cc_list):
            _cals = list(getattr(_cc, "calibrators", None) or getattr(_cc, "calibrators_", None) or [])
            _cc_classes = getattr(_cc, "classes", None)
            if _cc_classes is None:
                _cc_classes = getattr(_cc, "classes_", None)
            if _cc_classes is None:
                _cc_classes = []
            _cc_classes = list(_cc_classes)
            for _j, _cal in enumerate(_cals):
                _iso = getattr(_cal, "isotonic_", _cal)
                if _j < len(_cc_classes):
                    _cls = str(_cc_classes[_j])
                elif _ci < len(classes):
                    _cls = classes[_ci]
                else:
                    _cls = str(_j)
                calibrators_out.append({
                    "class": _cls,
                    "x_thresholds": [float(x) for x in getattr(_iso, "X_thresholds_", [])],
                    "y_thresholds": [float(y) for y in getattr(_iso, "y_thresholds_", [])],
                })
    enhanced07 = {
        "notebook": "07_ensemble_comparison.ipynb",
        "status": "ok",
        "base_models": BASE_ORDER,
        "meta_features": meta_feature_names,
        "selection": sel_note,
        "best_by_validation_brier": best_name,
        "chosen_strategy": chosen_name,
        "assembly_weights": _weights,
        "validation_comparison": val_comparison,
        "comparison": comparison,
        "meta_learner": {
            "type": "LogisticRegression",
            "classes": [str(c) for c in meta.classes_],
            "coefficients": meta.coef_.tolist(),
            "intercepts": meta.intercept_.tolist(),
        },
        "calibration": {"method": "isotonic", "note": calib_note, "calibrators": calibrators_out},
        "data_mode": sorted(set(eds["data_mode"])) if "data_mode" in eds.columns else ["unknown"],
        "warning": "Stacking meta-learner and calibration are fitted on validation data only; test is evaluated once. FinBERT/Qwen pseudo-probabilities are a deterministic score mapping, not trained classifiers.",
    }
    print("chosen strategy:", chosen_name)
except Exception as exc:
    enhanced07 = {"notebook": "07_ensemble_comparison.ipynb", "status": "error", "error": str(exc)}
    print("enhanced stacking unavailable; base comparison above still stands:", exc)
save_result("07_ensemble_enhanced", enhanced07)
save_result("07_ensemble_results", enhanced07)  # backward-compatible alias (supersedes lr/rf-only payload)
"""),
        md("""
Next: `08_historical_backtesting.ipynb`.

Calibration was fitted on validation data and reported on test data. If the sample is
synthetic, the result demonstrates the pipeline, not a real edge.
"""),
    ]


def nb_08() -> list[dict]:
    return [
        md("""
# 08 - Historical backtesting
Simulate a chronological research protocol on stored predictions and outcomes (via the
API) or on clearly-labelled sample data when no evaluated history exists.

The protocol enforces:
- 70/15/15 chronological partitions with an embargo
- event-level grouping (one event cannot straddle partitions)
- no future prices or news
- benchmark-adjusted abnormal returns for evaluation
"""),
        code("!pip -q install pandas scikit-learn matplotlib requests"),
        code(COMMON),
        code("""
# Attempt real evaluated predictions first. Synthetic demo outcomes are excluded.
evaluated = None
try:
    page = api_get("/predictions", {"limit": 500, "status": "EVALUATED"})
    frame = pd.DataFrame(page.get("items", []))
    if not frame.empty and "outcome" in frame:
        frame = frame[frame["outcome"].notna()].copy()
        frame = frame[~frame["is_synthetic"].astype(bool)]
        if not frame.empty:
            frame["published_at"] = pd.to_datetime(frame["predicted_at"], utc=True)
            frame["actual_label"] = frame["outcome"].apply(lambda o: (o or {}).get("outcome_label"))
            frame["abnormal_return"] = frame["outcome"].apply(lambda o: (o or {}).get("abnormal_return"))
            evaluated = frame
            print("real evaluated predictions:", len(evaluated))
except Exception as exc:
    print("Prediction API unavailable:", exc)

if evaluated is None:
    print("=" * 78)
    print("NO REAL EVALUATED PREDICTIONS AVAILABLE.")
    print("Building a SYNTHETIC demonstration from sample headlines and sample prices.")
    print("Nothing in this notebook is evidence of real model performance.")
    print("=" * 78)
    dataset, prices = build_dataset(horizon=3)
    POSITIVE_WORDS = {"beat", "surge", "growth", "profit", "upgrade", "approval", "strong", "gain"}
    NEGATIVE_WORDS = {"miss", "fall", "drop", "warning", "downgrade", "investigation", "loss", "cut"}
    def direction(text):
        words = re.findall(r"[a-z]+", str(text).lower())
        score = sum(w in POSITIVE_WORDS for w in words) - sum(w in NEGATIVE_WORDS for w in words)
        return "bullish" if score > 0 else "bearish" if score < 0 else "neutral"
    evaluated = dataset.assign(
        direction=dataset["text"].apply(direction),
        actual_label=dataset["label_3d"],
        abnormal_return=dataset["ret_3d"],  # raw return proxy; real evaluation uses benchmark-adjusted returns
        p_bullish=0.5, p_bearish=0.3, p_neutral=0.2,
    )
evaluated["published_at"] = pd.to_datetime(evaluated["published_at"], utc=True)
print(evaluated[["published_at", "headline", "direction", "actual_label"]].head())
"""),
        code("""
# Chronological split with embargo and event grouping.
ordered = evaluated.sort_values("published_at").drop_duplicates(subset=["headline"]).reset_index(drop=True)
n = len(ordered)
cut1, cut2 = int(n * 0.70), int(n * 0.85)
t1, t2 = ordered.loc[cut1, "published_at"], ordered.loc[cut2, "published_at"]
embargo = pd.Timedelta(days=5)
train = ordered[ordered["published_at"] < t1]
val = ordered[(ordered["published_at"] >= t1 + embargo) & (ordered["published_at"] < t2)]
test = ordered[ordered["published_at"] >= t2 + embargo]
print("train/val/test:", len(train), len(val), len(test))

# Leakage assertions
assert train["published_at"].max() < val["published_at"].min() if len(val) else True
assert val["published_at"].max() < test["published_at"].min() if len(val) and len(test) else True
assert not set(train["headline"]) & set(test["headline"])
print("leakage assertions passed")
"""),
        code("""
# Evaluation on the final test partition.
from sklearn.metrics import accuracy_score, balanced_accuracy_score, classification_report

actual = test["actual_label"]
predicted = test["direction"]
print("accuracy:", round(accuracy_score(actual, predicted), 4))
print("balanced accuracy:", round(balanced_accuracy_score(actual, predicted), 4))
print(classification_report(actual, predicted, zero_division=0))

if "abnormal_return" in test:
    grouped = test.dropna(subset=["abnormal_return"]).groupby("direction")["abnormal_return"].agg(["count", "mean", "median"])
    display(grouped)
"""),
        code("""
import matplotlib.pyplot as plt

fig, axes = plt.subplots(1, 2, figsize=(13, 4))
returns = test["abnormal_return"].dropna()
axes[0].hist(returns, bins=25, color="#4f8cff", alpha=0.8)
axes[0].axvline(0, color="white", linewidth=0.8)
axes[0].set_title("Distribution of outcomes (test)")
axes[0].set_xlabel("abnormal / proxy return")

ordered_test = test.dropna(subset=["abnormal_return"]).sort_values("published_at")
axes[1].plot(ordered_test["published_at"], ordered_test["abnormal_return"].cumsum(), color="#2fd6a0")
axes[1].axhline(0, color="white", linewidth=0.8)
axes[1].set_title("Cumulative outcome diagnostic (NOT P&L)")
axes[1].tick_params(axis="x", rotation=30)
plt.tight_layout()
chart_path = OUTPUT_DIR / "08_backtest_chart.png"
plt.savefig(chart_path, dpi=120)
plt.show()
print("saved", chart_path)
"""),
        code("""
# Enhanced backtest: enhanced XGBoost (notebook 06 recipe) on the chronological test
# split, with simple transaction costs. Diagnostic only - overlapping 3d horizons are
# approximated as sequential per-event returns, so this is NOT a tradable P&L simulation.
enhanced_backtest = {"status": "skipped", "reason": "not run"}
try:
    import scipy.sparse as sp
    import xgboost as xgb
    from sklearn.preprocessing import LabelEncoder, StandardScaler

    COST_RATE = 0.001  # 0.1% per unit of position turnover
    ds8, _prices8 = load_enhanced_dataset()
    ds8["lexicon_sentiment_score"] = ds8["text"].fillna("").astype(str).apply(lexicon_sentiment_score)
    enh_train, enh_val, enh_test = chronological_split(ds8)
    if len(enh_train) >= 10 and len(enh_test) >= 3 and "ret_3d" in enh_test.columns:
        _tfidf8 = [c for c in ds8.columns if c.startswith("tfidf_")]
        _vec8 = None
        if not _tfidf8:
            _vec8 = TfidfVectorizer(max_features=100, stop_words="english", ngram_range=(1, 2), sublinear_tf=True)
            _vec8.fit(enh_train["text"].fillna("").astype(str))
            _tfidf8 = _vec8.get_feature_names_out().tolist()
        _num8 = [c for c in TECHNICAL_FEATURES + SENTIMENT_FEATURES + ["lexicon_sentiment_score"] if c in ds8.columns]
        _scaler8 = StandardScaler().fit(enh_train[_num8].fillna(0.0)) if _num8 else None

        def _mat8(frame):
            text_m = _vec8.transform(frame["text"].fillna("").astype(str)) if _vec8 is not None else sp.csr_matrix(frame[_tfidf8].fillna(0.0).to_numpy(dtype=float))
            if _scaler8 is None:
                return text_m.tocsr()
            return sp.hstack([text_m, sp.csr_matrix(_scaler8.transform(frame[_num8].fillna(0.0)))]).tocsr()

        _enc8 = LabelEncoder().fit(enh_train["label_3d"])
        _y8 = _enc8.transform(enh_train["label_3d"])
        _cnt8 = np.maximum(np.bincount(_y8, minlength=len(_enc8.classes_)).astype(float), 1.0)
        _w8 = len(_y8) / (len(_enc8.classes_) * _cnt8[_y8])
        _model8 = xgb.XGBClassifier(
            objective="multi:softprob", n_estimators=200, max_depth=6, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8, tree_method="hist",
            scale_pos_weight=float(_cnt8.max() / _cnt8.min()),
            random_state=RANDOM_STATE, eval_metric="mlogloss", num_class=len(_enc8.classes_),
        ).fit(_mat8(enh_train), _y8, sample_weight=_w8)
        _proba8 = _model8.predict_proba(_mat8(enh_test))
        _pred8 = _enc8.inverse_transform(_proba8.argmax(axis=1))
        _metrics8 = classification_metrics(enh_test["label_3d"], _pred8, _proba8, list(_enc8.classes_))
        _metrics8["ece"] = expected_calibration_error(enh_test["label_3d"], _proba8, list(_enc8.classes_))
        _metrics8["accuracy_ci_bootstrap_95"] = bootstrap_accuracy_ci(enh_test["label_3d"], _pred8, n_resamples=100)

        _pos_map = {"bullish": 1.0, "bearish": -1.0, "neutral": 0.0}
        _positions = np.array([_pos_map.get(str(p), 0.0) for p in _pred8], dtype=float)
        _rets = pd.to_numeric(enh_test["ret_3d"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        _prev = 0.0
        _gross, _net, _costs = [], [], []
        for _p, _r in zip(_positions, _rets):
            _cost = COST_RATE * abs(_p - _prev)
            _gross.append(_p * _r)
            _net.append(_p * _r - _cost)
            _costs.append(_cost)
            _prev = _p
        _gross = np.array(_gross); _net = np.array(_net)
        _curve = np.cumprod(1.0 + _net)
        _peak = np.maximum.accumulate(np.concatenate([[1.0], _curve]))[1:]
        _drawdown = _curve / np.maximum(_peak, 1e-12) - 1.0
        enhanced_backtest = {
            "status": "ok",
            "data_mode": sorted(set(ds8["data_mode"])) if "data_mode" in ds8.columns else ["unknown"],
            "n_test": int(len(enh_test)),
            "directional_accuracy": float(_metrics8["accuracy"]),
            "test_accuracy": float(_metrics8["accuracy"]),
            "test_balanced_accuracy": float(_metrics8["balanced_accuracy"]),
            "metrics": _metrics8,
            "cumulative_return_gross": float(np.prod(1.0 + _gross) - 1.0) if len(_gross) else 0.0,
            "cumulative_return_net": float(np.prod(1.0 + _net) - 1.0) if len(_net) else 0.0,
            "max_drawdown_net": float(_drawdown.min()) if len(_drawdown) else 0.0,
            "sharpe_per_event_net": float(_net.mean() / _net.std(ddof=1)) if len(_net) > 1 and _net.std(ddof=1) > 0 else 0.0,
            "cost_rate_per_unit_turnover": COST_RATE,
            "total_cost": float(np.sum(_costs)),
            "n_position_changes": int(np.sum(np.abs(np.diff(np.concatenate([[0.0], _positions]))) > 0)),
            "return_basis": "raw ret_3d applied to signal position (diagnostic approximation; real evaluation uses benchmark-adjusted abnormal returns)",
            "disclaimer": "Directional accuracy is not profitability. Simple 0.1% turnover cost only; no slippage, market impact, borrow, or survivorship modelling.",
        }
        print(json.dumps({k: enhanced_backtest[k] for k in ["status", "n_test", "directional_accuracy", "cumulative_return_net", "max_drawdown_net", "sharpe_per_event_net"]}, indent=2))
    else:
        enhanced_backtest = {"status": "skipped", "reason": "insufficient enhanced test rows or missing ret_3d"}
except Exception as exc:
    enhanced_backtest = {"status": "error", "error": str(exc)}
    print("enhanced backtest unavailable:", exc)
save_result("08_backtest_enhanced", enhanced_backtest)
"""),
        code("""
summary = {
    "notebook": "08_historical_backtesting.ipynb",
    "data_mode": "live" if "is_synthetic" in evaluated.columns and not evaluated["is_synthetic"].any() else "synthetic-demo",
    "train": len(train), "validation": len(val), "test": len(test),
    "embargo_days": 5,
    "test_accuracy": float(accuracy_score(actual, predicted)),
    "test_balanced_accuracy": float(balanced_accuracy_score(actual, predicted)),
    "enhanced_backtest_status": enhanced_backtest.get("status", "skipped") if isinstance(globals().get("enhanced_backtest"), dict) else "skipped",
    "disclaimer": "Directional accuracy is not profitability. The enhanced cell models a simple 0.1% turnover cost; slippage, market impact and survivorship bias are not modelled.",
}
print(json.dumps(summary, indent=2))
save_result("08_backtest_results", summary)
"""),
        md("""
Next: `09_live_shadow_testing.ipynb`.

A high hit rate on a handful of events is not statistical evidence. Require many
independent, forward-recorded predictions before trusting any model.
"""),
    ]


def nb_09() -> list[dict]:
    return [
        md("""
# 09 - Live shadow testing
Connect to the backend job queue, receive real news events, run a local model, submit
immutable predictions and heartbeat while working.

The production app never depends on this notebook: if Colab disconnects, queued jobs
remain queued and leases expire safely. Predictions are timestamped on the server.

**Token safety:** put the experiment token in Colab Secrets (`MARKETPULSE_TOKEN`). Never
print it, never put it in the frontend.
"""),
        code("!pip -q install requests pandas"),
        code("""
import getpass, json, os, time, uuid
from datetime import datetime, timezone

import numpy as np
import requests

def _colab_secret(name, prompt=None):
    # Colab Secrets first (userdata), then env var - secrets do NOT auto-populate os.environ,
    # and a stale env value must never shadow the current secret.
    try:
        from google.colab import userdata
        value = (userdata.get(name) or "").strip()
        if value:
            return value
    except Exception:
        pass
    value = os.environ.get(name, "").strip()
    if value:
        return value
    return getpass.getpass(prompt).strip() if prompt else ""

API_URL = (_colab_secret("MARKETPULSE_API_URL") or "http://localhost:8000/api").rstrip("/")
TOKEN = _colab_secret("MARKETPULSE_TOKEN", "Experiment token (hidden): ")
os.environ["MARKETPULSE_API_URL"] = API_URL
os.environ["MARKETPULSE_TOKEN"] = TOKEN
if "localhost" in API_URL or "127.0.0.1" in API_URL:
    print("WARNING: API_URL is still localhost — set the MARKETPULSE_API_URL Colab secret "
          "(with Notebook access ON) to your deployed backend, e.g. https://<host>/api")
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
WORKER_ID = f"colab-shadow-{uuid.uuid4().hex[:8]}"
MODEL_NAME = "colab-lexicon-baseline"
MODEL_VERSION = "0.1"
MAX_JOBS = int(os.environ.get("MAX_JOBS", "3"))
IDLE_WAIT_SECONDS = int(os.environ.get("IDLE_WAIT_SECONDS", "45"))
print("worker:", WORKER_ID, "| API:", API_URL, "| token set:", bool(TOKEN))
"""),
        code("""
def api_get(path, params=None):
    response = requests.get(f"{API_URL}{path}", params=params or {}, headers=HEADERS, timeout=40)
    response.raise_for_status()
    return response.json()

def api_post(path, body):
    response = requests.post(f"{API_URL}{path}", json=body, headers=HEADERS, timeout=60)
    response.raise_for_status()
    return response.json()

heartbeat = api_post("/ml/heartbeat", {"worker_id": WORKER_ID, "current_model": MODEL_NAME})
print("heartbeat ok:", heartbeat["worker_id"], heartbeat["last_seen_at"])
"""),
        code("""
# Lightweight local model. Swap in FinBERT/Qwen when the environment supports them.
POSITIVE_WORDS = {"beat", "beats", "surge", "jump", "record", "growth", "profit", "upgrade", "approval", "wins", "strong", "buyback", "dividend", "gain", "higher", "launch", "contract"}
NEGATIVE_WORDS = {"miss", "fall", "drop", "slump", "warning", "downgrade", "investigation", "lawsuit", "fraud", "default", "bankruptcy", "loss", "weak", "resign", "recall", "breach", "cut", "penalty", "ban"}

def build_prediction(event):
    text = f"{event.get('headline', '')} {event.get('summary', '')}".lower()
    words = text.split()
    net = sum(w.strip(".,:;!?()") in POSITIVE_WORDS for w in words) - sum(w.strip(".,:;!?()") in NEGATIVE_WORDS for w in words)
    score = max(-1.0, min(1.0, net * 0.25))
    weights = np.exp(np.array([1.8 * score, -1.8 * score, 0.4]))
    probs = weights / weights.sum()
    bullish, bearish, neutral = [round(float(p), 6) for p in probs]
    neutral = round(1 - bullish - bearish, 6)
    direction = "bullish" if bullish >= max(bearish, neutral) else "bearish" if bearish >= neutral else "neutral"
    if max(bullish, bearish, neutral) < 0.42:
        direction = "uncertain"
    horizon = int(event.get("horizon_days", 3))
    return {
        "event_category": event.get("event_category") or "other",
        "ticker": event["ticker"],
        "exchange": event["exchange"],
        "company_name": event.get("company_name") or event["ticker"],
        "sentiment": "positive" if score > 0.12 else "negative" if score < -0.12 else "neutral",
        "direction": direction,
        "impact_category": "high" if abs(score) > 0.5 else "medium" if abs(score) > 0.2 else "low",
        "probabilities": {"bullish": bullish, "bearish": bearish, "neutral": neutral},
        "expected_abnormal_return": round(score * 0.02, 5),
        "horizon_days": horizon,
        "model_confidence": round(0.35 + 0.4 * abs(score), 4),
        "evidence_quality": float(event.get("evidence_quality", 0.5)),
        "event_novelty": float(event.get("novelty", 0.5)),
        "explanation": f"Lexicon shadow model: net sentiment {net:+d} from headline+summary. Uncalibrated; for pipeline validation only.",
        "source_urls": [u for u in [event.get("url")] if u and str(u).startswith("http")],
        "risk_factors": ["Lexicon models ignore context and negation"],
        "missing_information": ["Not calibrated", "No fundamentals or order-flow"],
        "model_name": MODEL_NAME,
        "model_version": MODEL_VERSION,
        "is_calibrated": False,
    }

# Self-test on a synthetic example (not a market claim).
example = {"headline": "Company beats earnings estimates", "summary": "Strong profit growth", "ticker": "TEST", "exchange": "TEST", "horizon_days": 3}
print(json.dumps(build_prediction(example), indent=2)[:600])
"""),
        code("""
completed, failed = 0, 0
for iteration in range(MAX_JOBS):
    try:
        job = api_get("/ml/jobs/next", {"worker_id": WORKER_ID, "lease_seconds": 900})
    except Exception as exc:
        print("claim failed; retrying after backoff:", exc)
        time.sleep(15)
        continue

    if job is None:
        print(f"no pending job ({iteration + 1}/{MAX_JOBS}); waiting {IDLE_WAIT_SECONDS}s")
        time.sleep(IDLE_WAIT_SECONDS)
        continue

    print("claimed", job["id"], "attempt", job["attempts"])
    try:
        events = job.get("payload", {}).get("events", [])
        predictions = []
        for event in events:
            predictions.append({
                "event_id": event["event_id"],
                "instrument_id": event["instrument_id"],
                "output": build_prediction(event),
            })
        ack = api_post(f"/ml/jobs/{job['id']}/result", {
            "worker_id": WORKER_ID,
            "model_name": MODEL_NAME,
            "model_version": MODEL_VERSION,
            "metrics": {"events_processed": len(events)},
            "predictions": predictions,
            "logs": f"shadow run {datetime.now(timezone.utc).isoformat()}",
        })
        print("submitted:", json.dumps(ack, indent=2)[:800])
        completed += 1
        api_post("/ml/heartbeat", {
            "worker_id": WORKER_ID,
            "current_job_id": job["id"],
            "current_model": MODEL_NAME,
        })
    except KeyboardInterrupt:
        print("interrupted by user; the lease will expire and the job will be requeued")
        break
    except Exception as exc:
        failed += 1
        print("job failed (lease will expire -> requeue):", exc)
        time.sleep(10)

print("session finished | completed:", completed, "failed:", failed)
"""),
        md("""
Resume behaviour: if the runtime dies mid-job, the lease expires and the backend requeues
the job. Result submission is idempotent per job and result hash - resubmitting the same
result is safe, submitting a different one is rejected.

Next: `10_final_research_report.ipynb`.
"""),
    ]


def nb_10() -> list[dict]:
    return [
        md("""
# 10 - Final research report
Aggregate all experiment result files, compare models, analyse errors and summarise
limitations. If no real results exist, the report says so explicitly instead of
inventing numbers.
"""),
        code("!pip -q install pandas scikit-learn matplotlib requests"),
        code(COMMON),
        code("""
result_files = sorted(OUTPUT_DIR.glob("*.json"))
print("result files found:", len(result_files))
for path in result_files:
    print("-", path.name)
"""),
        code("""
METRIC_KEYS = ("accuracy", "balanced_accuracy", "f1_macro", "f1", "precision", "recall", "brier_multiclass", "brier", "calibration_error", "ece", "mae", "mae_abnormal_return")
rows = []

def walk(node, path=""):
    if isinstance(node, dict):
        metric_values = {k: node[k] for k in METRIC_KEYS if k in node and isinstance(node[k], (int, float))}
        if metric_values:
            rows.append({"source": path, **metric_values})
        for key, value in node.items():
            if isinstance(value, (dict, list)):
                walk(value, f"{path}/{key}" if path else str(key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            walk(value, f"{path}[{index}]")

for path in result_files:
    try:
        payload = json.loads(path.read_text())
    except Exception:
        continue
    walk(payload, path.stem)

metrics_table = pd.DataFrame(rows)
if metrics_table.empty:
    print("No numeric metrics found yet. Run notebooks 03-08 first.")
else:
    display(metrics_table.sort_values("accuracy", ascending=False, na_position="last").head(30))
"""),
        code("""
# Error analysis on a sample dataset with the lexer baseline. Real error analysis
# should use stored predictions from the API, grouped by event category and source.
dataset, prices = build_dataset(horizon=3)
POSITIVE_WORDS = {"beat", "surge", "growth", "profit", "upgrade", "approval", "strong", "gain"}
NEGATIVE_WORDS = {"miss", "fall", "drop", "warning", "downgrade", "investigation", "loss", "cut"}

def direction(text):
    words = re.findall(r"[a-z]+", str(text).lower())
    score = sum(w in POSITIVE_WORDS for w in words) - sum(w in NEGATIVE_WORDS for w in words)
    return "bullish" if score > 0 else "bearish" if score < 0 else "neutral"

dataset["predicted"] = dataset["text"].apply(direction)
errors = dataset[dataset["predicted"] != dataset["label_3d"]]
print("error rate:", round(len(errors) / max(len(dataset), 1), 4))
display(errors[["published_at", "headline", "predicted", "label_3d"]].head(15))
print("\\nErrors by category:")
display(errors.groupby("event_category").size().sort_values(ascending=False).head(10) if "event_category" in errors else "no category column")

if "data_mode" in dataset and any("synthetic" in str(m) or m == "demo" for m in set(dataset["data_mode"])):
    print("\\nWARNING: this error analysis uses SYNTHETIC SAMPLE DATA.")
"""),
        code("""
# ECE summary + bootstrap confidence intervals (stored by notebooks 06-08) + lexicon CI here.
if not metrics_table.empty and "ece" in metrics_table.columns and metrics_table["ece"].notna().any():
    ece_table = metrics_table.dropna(subset=["ece"]).sort_values("ece")
    print("ECE by model (lower is better calibrated):")
    display(ece_table[["source", "accuracy", "balanced_accuracy", "f1_macro", "ece"]].head(20))
else:
    ece_table = pd.DataFrame()
    print("No ECE values stored yet. Run enhanced notebooks 06/07/08 first.")

ci_rows = []
def _walk_ci(node, path=""):
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, list) and len(value) == 2 and ("ci" in str(key).lower() or "bootstrap" in str(key).lower()):
                try:
                    lo, hi = float(value[0]), float(value[1])
                    ci_rows.append({"source": f"{path}/{key}", "ci_low": lo, "ci_high": hi, "ci_width": hi - lo})
                except Exception:
                    pass
            if isinstance(value, (dict, list)):
                _walk_ci(value, f"{path}/{key}" if path else str(key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            _walk_ci(value, f"{path}[{index}]")

for _path in result_files:
    try:
        _walk_ci(json.loads(_path.read_text()), _path.stem)
    except Exception:
        continue
stored_ci_df = pd.DataFrame(ci_rows)
if not stored_ci_df.empty:
    print("stored bootstrap CIs from enhanced notebooks:")
    display(stored_ci_df.head(30))
else:
    print("No stored bootstrap CIs found yet (enhanced notebooks 06-08 store accuracy_ci_bootstrap_95).")

lexicon_ci = bootstrap_accuracy_ci(dataset["label_3d"], dataset["predicted"]) if "predicted" in dataset.columns else [float("nan"), float("nan")]
print("lexicon baseline accuracy 95% bootstrap CI (100 resamples):", lexicon_ci)

def _dig(obj, *keys):
    cur = obj
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return float("nan")
        cur = cur[k]
    try:
        return float(cur)
    except Exception:
        return float("nan")

def _load_out(name):
    p = OUTPUT_DIR / f"{name}.json"
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except Exception:
        return {}

_r06 = _load_out("06_xgboost_enhanced_results") or _load_out("06_xgboost_results")
_r07 = _load_out("07_ensemble_enhanced") or _load_out("07_ensemble_results")
_r08 = _load_out("08_backtest_enhanced")
_after07 = float("nan")
if isinstance(_r07, dict) and isinstance(_r07.get("comparison"), dict) and _r07["comparison"]:
    _after07 = max(_dig(v, "accuracy") for v in _r07["comparison"].values())
_after08 = _dig(_r08, "test_accuracy")
if not np.isfinite(_after08):
    _after08 = _dig(_r08, "directional_accuracy")
comparison_df = pd.DataFrame([
    {"notebook": "06_xgboost_market_prediction (1d)", "before_reported_accuracy": 0.46, "after_measured_accuracy": _dig(_r06, "horizons", "1", "metrics", "accuracy")},
    {"notebook": "07_ensemble_comparison", "before_reported_accuracy": 0.69, "after_measured_accuracy": _after07},
    {"notebook": "08_historical_backtesting (synthetic)", "before_reported_accuracy": 0.23, "after_measured_accuracy": _after08},
])
comparison_df["change_pp"] = (comparison_df["after_measured_accuracy"] - comparison_df["before_reported_accuracy"]) * 100
print("before = task-brief previously reported approximations (synthetic data); after = measured in THIS run's output JSONs (blank if not run).")
display(comparison_df)
"""),
        code("""
report = {
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "notebooks_with_results": [path.stem for path in result_files],
    "metrics_rows": 0 if metrics_table.empty else int(len(metrics_table)),
    "ece_rows": 0 if metrics_table.empty or "ece" not in metrics_table.columns else int(metrics_table["ece"].notna().sum()),
    "bootstrap_ci": {
        "lexicon_baseline_accuracy_95": globals().get("lexicon_ci"),
        "stored_cis": (globals().get("stored_ci_df", pd.DataFrame()).to_dict("records") if not globals().get("stored_ci_df", pd.DataFrame()).empty else []),
    },
    "before_after_comparison": globals().get("comparison_df", pd.DataFrame()).fillna("").to_dict("records") if not globals().get("comparison_df", pd.DataFrame()).empty else [],
    "known_limitations": [
        "No real evaluated history may exist; synthetic sample results are not market evidence.",
        "Directional accuracy is not profitability; notebook 08 enhanced cell models a simple 0.1% turnover cost only (no slippage, market impact or survivorship modelling).",
        "Transformer/LLM probabilities are uncalibrated unless calibration is fitted on validation data (see notebook 07 ECE/calibration).",
        "Entity mapping depends on a limited starter universe and alias list.",
        "Delayed sources are never treated as real-time.",
    ],
    "next_steps": [
        "Collect real news for several weeks, evaluate benchmark-adjusted outcomes.",
        "Calibrate every probability model on validation data and report Brier/ECE.",
        "Expand the instrument universe with exchange symbol masters.",
        "Re-run 08 and 10 after enough forward-recorded predictions accumulate.",
    ],
}
save_result("10_final_report_meta", report)
save_result("10_final_report_enhanced", report)
print(json.dumps(report, indent=2))
"""),
        md("""
## Summary template

Fill this in from the tables above - never invent numbers:

| Question | Answer |
|---|---|
| Did the best model beat the majority baseline on balanced accuracy? | from notebook 03/06 |
| Is the Brier score better than a uniform forecast? | from notebook 07 |
| Does accuracy survive on the chronological test set? | from notebook 08 |
| Are results based on real or synthetic data? | check `data_mode` |

Final disclaimer: MarketPulse AI is a personal research tool. It does not place trades and
its outputs are not investment advice.
"""),
    ]


# ---------------------------------------------------------------------------
# Sample data (clearly synthetic)
# ---------------------------------------------------------------------------


def generate_sample_data() -> None:
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    tickers = {
        "AAPL": (190.0, 0.014),
        "RELIANCE": (2900.0, 0.013),
        "^NSEI": (22000.0, 0.009),
        "SPY": (550.0, 0.008),
        "NVDA": (900.0, 0.025),
    }
    price_rows = []
    dates = pd_date_range("2024-01-01", periods=260, freq="B")
    for ticker, (start, vol) in tickers.items():
        price = start
        for day in dates:
            price = max(1.0, price * (1 + rng.gauss(0.0003, vol)))
            open_ = price * (1 + rng.gauss(0, 0.003))
            high = max(open_, price) * (1 + abs(rng.gauss(0, 0.004)))
            low = min(open_, price) * (1 - abs(rng.gauss(0, 0.004)))
            price_rows.append(
                {
                    "ticker": ticker,
                    "timestamp": f"{day}T12:00:00+00:00",
                    "open": round(open_, 2),
                    "high": round(high, 2),
                    "low": round(low, 2),
                    "close": round(price, 2),
                    "volume": rng.randint(100_000, 8_000_000),
                    "is_synthetic": 1,
                    "data_mode": "synthetic-sample",
                }
            )

    companies = {
        "AAPL": "Apple Inc.",
        "RELIANCE": "Reliance Industries",
        "^NSEI": "NIFTY 50 index",
        "SPY": "S&P 500 ETF",
        "NVDA": "NVIDIA Corp",
    }
    templates = [
        ("{company} beats quarterly earnings estimates", "earnings_surprise", "positive"),
        ("{company} shares fall after profit warning", "profit_warning", "negative"),
        ("{company} announces acquisition of smaller rival", "acquisition", "positive"),
        ("Regulator opens investigation into {company} disclosures", "regulatory_investigation", "negative"),
        ("{company} wins major government contract", "government_contract", "positive"),
        ("{company} launches new product line", "product_launch", "positive"),
        ("Analyst downgrades {company} on valuation concerns", "analyst_downgrade", "negative"),
        ("{company} reports supply-chain disruption", "supply_chain_disruption", "negative"),
        ("{company} approves share buyback programme", "buyback", "positive"),
        ("{company} faces cyberattack on customer systems", "cyberattack", "negative"),
        ("Interest rate decision affects {company} outlook", "interest_rate_change", "neutral"),
        ("{company} dividend announcement disappoints investors", "dividend", "negative"),
    ]
    event_rows = []
    for index in range(90):
        ticker = rng.choice(list(tickers))
        template, category, sentiment = rng.choice(templates)
        company = companies[ticker]
        day = dates[rng.randrange(10, len(dates) - 10)]
        headline = "[SYNTHETIC SAMPLE] " + template.format(company=company) + f" #{index:03d}"
        event_rows.append(
            {
                "id": f"sample-event-{index:03d}",
                "published_at": f"{day}T{rng.randrange(3, 15):02d}:{rng.randrange(0, 60):02d}:00+00:00",
                "headline": headline,
                "summary": "[SYNTHETIC SAMPLE] Generated headline for pipeline testing only. Not real news.",
                "ticker": ticker,
                "event_category": category,
                "sentiment": sentiment,
                "source_name": "Synthetic sample generator",
                "data_mode": "synthetic-sample",
                "synthetic": 1,
            }
        )

    import csv

    with (SAMPLE_DIR / "sample_prices.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(price_rows[0].keys()))
        writer.writeheader()
        writer.writerows(price_rows)
    with (SAMPLE_DIR / "sample_events.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(event_rows[0].keys()))
        writer.writeheader()
        writer.writerows(event_rows)
    (SAMPLE_DIR / "README.md").write_text(
        "# Synthetic sample data\n\n"
        "These files are generated by `notebooks/generate_notebooks.py`. They exist so the\n"
        "notebooks can be tested without real provider credentials or evaluated history.\n\n"
        "**They are not real market data.** Every headline is prefixed with\n"
        "`[SYNTHETIC SAMPLE]` and every price row has `is_synthetic=1` and\n"
        "`data_mode=synthetic-sample`. Never use these numbers to claim model performance.\n",
        encoding="utf-8",
    )
    print(f"wrote sample data to {SAMPLE_DIR}")


def pd_date_range(start: str, periods: int, freq: str) -> list[str]:
    """Business-day date strings without pandas (keeps this script dependency-free)."""
    from datetime import date, timedelta

    current = date.fromisoformat(start)
    output: list[str] = []
    while len(output) < periods:
        if freq == "B" and current.weekday() >= 5:
            current += timedelta(days=1)
            continue
        output.append(current.isoformat())
        current += timedelta(days=1)
    return output


def main() -> None:
    generate_sample_data()
    write_notebook("00_environment_and_connectivity.ipynb", nb_00())
    write_notebook("01_historical_data_collection.ipynb", nb_01())
    write_notebook("02_dataset_preparation.ipynb", nb_02())
    write_notebook("03_baseline_models.ipynb", nb_03())
    write_notebook("04_finbert_deberta_experiments.ipynb", nb_04())
    write_notebook("05_qwen_experiments.ipynb", nb_05())
    write_notebook("06_xgboost_market_prediction.ipynb", nb_06())
    write_notebook("07_ensemble_comparison.ipynb", nb_07())
    write_notebook("08_historical_backtesting.ipynb", nb_08())
    write_notebook("09_live_shadow_testing.ipynb", nb_09())
    write_notebook("10_final_research_report.ipynb", nb_10())


if __name__ == "__main__":
    main()
