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

API_URL = os.environ.get("MARKETPULSE_API_URL", "http://localhost:8000/api").rstrip("/")
API_KEY = os.environ.get("MARKETPULSE_API_KEY", "")         # app key: read endpoints
EXPERIMENT_TOKEN = os.environ.get("MARKETPULSE_TOKEN", "")  # worker token: /ml endpoints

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
        SAMPLE_DIR = base / "sample_data"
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
    df = pd.read_csv(SAMPLE_DIR / "sample_events.csv")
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
    df = pd.read_csv(SAMPLE_DIR / "sample_prices.csv")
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

def build_dataset(horizon=3, limit=500):
    events = load_events(limit=limit)
    prices = load_prices()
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
    return dataset, prices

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
API_URL = os.environ.get("MARKETPULSE_API_URL", "http://localhost:8000/api").rstrip("/")
TOKEN = os.environ.get("MARKETPULSE_TOKEN", "")
if not TOKEN:
    try:
        from google.colab import userdata
        TOKEN = userdata.get("MARKETPULSE_TOKEN")
    except Exception:
        TOKEN = getpass.getpass("Experiment token (hidden input): ")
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
labels and split chronologically with an embargo.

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
# Save a portable prepared dataset (no nested JSON columns) and split metadata.
prepared_cols = [c for c in ["published_at", "headline", "summary", "ticker", "event_category", "sentiment", "text", "ret_1d", "ret_3d", "ret_5d", "label_3d", "data_mode"] if c in dataset.columns]
prepared = dataset[prepared_cols].copy()
prepared_path = OUTPUT_DIR / "prepared_dataset.csv"
prepared.to_csv(prepared_path, index=False)
split_meta = {
    "train": len(train), "validation": len(val), "test": len(test),
    "train_end": str(pd.to_datetime(train["published_at"]).max()),
    "validation_end": str(pd.to_datetime(val["published_at"]).max()),
    "embargo_days": 5,
    "data_mode": sorted(set(dataset["data_mode"])) if "data_mode" in dataset else ["unknown"],
    "warning": "Chronological split only; never use random splits for time-series events.",
}
print("saved", prepared_path)
save_result("02_split_metadata", split_meta)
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
import torch, transformers
print("torch", torch.__version__, "| transformers", transformers.__version__)
print("cuda available:", torch.cuda.is_available())
if torch.cuda.is_available():
    print(torch.cuda.get_device_name(0))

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
        trainer = Trainer(model=model, args=args, train_dataset=hf_train, tokenizer=tokenizer)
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
import torch, transformers
from transformers import AutoModelForCausalLM, AutoTokenizer

MODEL_ID = "Qwen/Qwen2.5-1.5B-Instruct"
print("cuda:", torch.cuda.is_available())
tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
model = AutoModelForCausalLM.from_pretrained(
    MODEL_ID,
    torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
    device_map="auto",
)
print("loaded", MODEL_ID)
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

dataset, prices = build_dataset(horizon=3)
sample = dataset.head(8)
records = []
for _, row in sample.iterrows():
    parsed, raw_text = run_qwen(row)
    records.append({
        "event_headline": row["headline"],
        "stored_category": row.get("event_category"),
        "price_label": row.get("label_3d"),
        "parsed": parsed,
        "parse_error": None if parsed else raw_text[:300],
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
        md("""
Next: `06_xgboost_market_prediction.ipynb`.

Structured extraction quality is measured by parse rate and field completeness. Never
silently "fix" malformed model JSON in production.
"""),
    ]


def nb_06() -> list[dict]:
    return [
        md("""
# 06 - XGBoost market prediction
Combine TF-IDF text features (fitted on train only) with market-derived features
(5-day momentum, 20-day volatility as of the event) and train gradient-boosted
classifiers for 1/3/5-day direction plus a return regressor.
"""),
        code("!pip -q install xgboost scikit-learn pandas requests"),
        code(COMMON),
        code("""
import scipy.sparse as sp
import xgboost as xgb
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import mean_absolute_error
from sklearn.preprocessing import LabelEncoder, StandardScaler

dataset, prices = build_dataset(horizon=3)

# Attach market features BEFORE splitting so indexes stay aligned.
feature_rows = [
    market_features_at(prices, row["ticker"], row["published_at"])
    for _, row in dataset.iterrows()
]
market = pd.DataFrame(feature_rows).fillna(0.0).add_prefix("mkt_")
market.index = dataset.index
dataset = pd.concat([dataset, market], axis=1)

train, val, test = chronological_split(dataset)
print("train/val/test:", len(train), len(val), len(test))
print(dataset[["mkt_mom_5d", "mkt_vol_20d"]].describe().loc[["mean", "std"]])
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

    vectorizer = TfidfVectorizer(max_features=1200, ngram_range=(1, 2), min_df=1, sublinear_tf=True)
    X_tr_text = vectorizer.fit_transform(tr["text"])
    X_va_text = vectorizer.transform(va["text"])
    X_te_text = vectorizer.transform(te["text"])

    numeric_cols = ["mkt_mom_5d", "mkt_vol_20d"]
    scaler = StandardScaler().fit(tr[numeric_cols])
    X_tr = sp.hstack([X_tr_text, sp.csr_matrix(scaler.transform(tr[numeric_cols]))]).tocsr()
    X_va = sp.hstack([X_va_text, sp.csr_matrix(scaler.transform(va[numeric_cols]))]).tocsr()
    X_te = sp.hstack([X_te_text, sp.csr_matrix(scaler.transform(te[numeric_cols]))]).tocsr()

    y_tr, y_va, y_te = encoder.transform(tr[target]), encoder.transform(va[target]), encoder.transform(te[target])
    classifier = xgb.XGBClassifier(
        objective="multi:softprob",
        n_estimators=250,
        max_depth=4,
        learning_rate=0.08,
        subsample=0.9,
        colsample_bytree=0.8,
        random_state=RANDOM_STATE,
        eval_metric="mlogloss",
        num_class=len(encoder.classes_),
    )
    classifier.fit(X_tr, y_tr, eval_set=[(X_va, y_va)], verbose=False)
    proba = classifier.predict_proba(X_te)
    predicted = encoder.inverse_transform(proba.argmax(axis=1))
    metrics = classification_metrics(te[target], predicted, proba, list(encoder.classes_))

    regressor = xgb.XGBRegressor(n_estimators=250, max_depth=3, learning_rate=0.08, random_state=RANDOM_STATE)
    reg_mask_tr = tr[f"ret_{horizon}d"].notna()
    reg_mask_te = te[f"ret_{horizon}d"].notna()
    mae = None
    if reg_mask_tr.sum() > 10 and reg_mask_te.sum() > 3:
        regressor.fit(X_tr[reg_mask_tr.values], tr.loc[reg_mask_tr, f"ret_{horizon}d"])
        reg_pred = regressor.predict(X_te[reg_mask_te.values])
        mae = float(mean_absolute_error(te.loc[reg_mask_te, f"ret_{horizon}d"], reg_pred))

    results["horizons"][str(horizon)] = {
        "metrics": metrics,
        "mae_return_regressor": mae,
        "train_rows": len(tr), "test_rows": len(te),
    }
    print(f"horizon {horizon}d: acc={metrics['accuracy']:.3f} bal_acc={metrics['balanced_accuracy']:.3f} brier={metrics.get('brier_multiclass')}")

# Feature importance for the last trained classifier.
importance = pd.Series(classifier.feature_importances_)
print("top numeric/text feature indices:", importance.sort_values(ascending=False).head(10).index.tolist())
save_result("06_xgboost_results", results)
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
summary = {
    "notebook": "08_historical_backtesting.ipynb",
    "data_mode": "live" if "is_synthetic" in evaluated.columns and not evaluated["is_synthetic"].any() else "synthetic-demo",
    "train": len(train), "validation": len(val), "test": len(test),
    "embargo_days": 5,
    "test_accuracy": float(accuracy_score(actual, predicted)),
    "test_balanced_accuracy": float(balanced_accuracy_score(actual, predicted)),
    "disclaimer": "Directional accuracy is not profitability. Transaction costs, slippage and survivorship bias are not modelled.",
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

API_URL = os.environ.get("MARKETPULSE_API_URL", "http://localhost:8000/api").rstrip("/")
TOKEN = os.environ.get("MARKETPULSE_TOKEN", "")
if not TOKEN:
    try:
        from google.colab import userdata
        TOKEN = userdata.get("MARKETPULSE_TOKEN")
    except Exception:
        TOKEN = getpass.getpass("Experiment token (hidden): ")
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
METRIC_KEYS = ("accuracy", "balanced_accuracy", "f1_macro", "f1", "precision", "recall", "brier_multiclass", "brier", "calibration_error", "mae", "mae_abnormal_return")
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
report = {
    "generated_at": datetime.now(timezone.utc).isoformat(),
    "notebooks_with_results": [path.stem for path in result_files],
    "metrics_rows": 0 if metrics_table.empty else int(len(metrics_table)),
    "known_limitations": [
        "No real evaluated history may exist; synthetic sample results are not market evidence.",
        "Directional accuracy is not profitability; costs and slippage are not modelled.",
        "Transformer/LLM probabilities are uncalibrated unless a calibration artifact is verified.",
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
