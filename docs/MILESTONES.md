# Milestones

Status is deliberately conservative. "Done" means implemented and tested in
this repository; "partial" means the architecture exists but real-world
execution depends on credentials, data or a deployment.

## M1 - Frontend architecture, FastAPI backend, PostgreSQL, migrations

**Status: done (SQLite dev fallback).**
- FastAPI app with modular routers, Pydantic contracts, Alembic initial migration.
- SQLAlchemy 2 models for the full schema; PostgreSQL via `DATABASE_URL` or
  SQLite for local dev/tests.
- React + TypeScript + Vite + Tailwind frontend with the 16 required pages and
  service-worker/manifest PWA support.
- **Remaining:** actual PostgreSQL deployment (local dev used SQLite), CI.

## M2 - Source registry and connector architecture

**Status: done.**
- Common `BaseConnector` interface: fetch/normalize/validate/deduplicate/
  health/rate-limit.
- Source registry with reliability grades, capabilities, polling, auth type,
  secret references, last success/error.
- Connector health dashboard and catalog endpoints.

## M3 - GDELT, SEC, NSE/BSE and RSS ingestion

**Status: partial, honestly.**
- RSS public feeds: implemented and verified (ET, Moneycontrol, Business
  Standard, Mint, CNBC, MarketWatch, SEC/Fed/FDA/ECB press).
- GDELT: implemented; a `429` was observed from this environment, so no live
  documents were ingested here.
- SEC EDGAR: implemented; requires a real `SEC_USER_AGENT` contact.
- NSE/BSE: adapters implemented; **restricted** - no authorized endpoint, so
  they report unavailable instead of scraping.
- Yahoo Finance RSS: disabled (404 during verification).

## M4 - Event processing, ticker mapping, deduplication

**Status: done.**
- UTC normalization with original timestamp/timezone preservation.
- Content hash + near-duplicate Jaccard detection, raw provenance retained.
- Taxonomy classification, novelty, evidence quality.
- Company/alias/uppercase-ticker matching with role/relevance and an entity
  relationship graph.

## M5 - Initial AI inference and structured predictions

**Status: done for the baseline; optional models implemented but unexecuted.**
- Strict `AIPredictionOutput` Pydantic contract and direction/probability
  consistency checks.
- Baseline heuristic always available; FinBERT/DeBERTa/Qwen/XGBoost/ensemble
  adapters report unavailability instead of simulating output.
- Immutable prediction persistence with model version and input hash.
- **Remaining:** run heavy models in a GPU environment, record real metrics.

## M6 - Google Colab authentication and job exchange

**Status: done.**
- Scoped hashed worker tokens, claim with lease, heartbeat, idempotent results,
  model registration, experiment records, status panel.
- Covered by backend tests (claim → submit → replay → conflict).

## M7 - Model experiments and dataset preparation

**Status: partial.**
- Eleven notebooks generated with real code, sample-data fallback and honest
  guards.
- Dataset preparation, baselines, FinBERT/DeBERTa, Qwen, XGBoost and ensemble
  notebook code exists.
- Experiment records use an MLflow-shaped params/metrics/artifacts schema, with
  an optional `/api/ml/experiments/{id}/export-mlflow` endpoint that reports
  when MLflow is not installed.
- **Remaining:** execute them with real data / GPU and store the resulting
  metrics. No results are claimed here.

## M8 - Historical backtesting and model comparison

**Status: done in code, awaiting real outcomes.**
- Chronological split, embargo, event grouping, baselines, Brier/ECE/AUC,
  persistence as experiment runs, leakage assertions in tests.
- **Remaining:** accumulate real evaluated predictions, then run it.

## M9 - Live shadow testing and accuracy tracker

**Status: done in code, awaiting live predictions.**
- Immutable prediction lifecycle, outcome evaluation, leaderboard,
  by-market/category/horizon breakdowns, 09 shadow notebook.
- **Remaining:** run a worker against live news for weeks.

## M10 - PWA, push notifications, deployment, hardening

**Status: partial.**
- PWA manifest, service worker, push handler, notification preferences,
  quiet hours, dedup and priority logic, FCM dispatch path.
- **Remaining:** Firebase credentials, real device delivery test, production
  deployment, CSP and dependency review.

---

## What is verified right now

- Backend test suite passes (see `docs/VERTICAL_SLICE.md` for the recorded count).
- Frontend typecheck, production build and component tests pass.
- A real RSS ingestion run created events from the Economic Times markets feed.
- Demo seed produces flagged synthetic data end-to-end.
- No real historical model performance has been measured. Nothing in this
  repository claims otherwise.
