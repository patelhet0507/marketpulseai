# Demo mode

Demo mode exists so the whole pipeline can be exercised without credentials.
It is **clearly labelled synthetic data**, never a simulation of real results.

## Create demo data

```bash
cd backend
alembic upgrade head
python -m app.cli seed --demo
```

This seeds:

- 13 exchanges (real reference data)
- 32 starter instruments with real tickers/names (reference data)
- 32 source registry entries (real URLs/statuses)
- 5 `[DEMO]` news events with a `demo-synthetic` source
- baseline predictions for those events
- 600 synthetic daily price bars for AAPL, RELIANCE, NIFTY 50, SPY, NVDA
- outcomes for predictions whose synthetic price window is complete

## How it is marked

| Layer | Marker |
|---|---|
| Price bars | `is_synthetic = true`, `source = "demo-synthetic"`, amber volume in charts |
| Events | `is_synthetic = true`, headline prefixed `[DEMO]`, source "Demo synthetic source" |
| Predictions | `is_synthetic` copied from the event |
| Outcomes | `is_synthetic = true`, refused by real evaluation unless explicitly allowed |
| UI | `DataModeBanner` shows "Demo data" on every affected page |
| API | list/detail responses carry `data_mode: demo` or `mixed` |
| Notebooks | sample CSVs prefixed `[SYNTHETIC SAMPLE]` with loud warnings |

## Exclusion rules (enforced in code)

- `AccuracySummary` counts synthetic outcomes separately and excludes them from
  accuracy/Brier/ECE.
- `GET /api/ml/metrics` excludes synthetic outcomes and reports their count.
- `BacktestService` refuses synthetic-only history unless `DEMO_MODE=true`, and
  then labels the run `data_mode = demo`.
- Notebook 10 warns whenever the dataset mode is synthetic.

## What demo mode must never be used for

- Tuning a model and then reporting performance on real data.
- Screenshots that imply real market coverage.
- Filling a missing provider response.
- Claiming a Colab experiment produced real metrics.

## Reset

```bash
# SQLite dev
rm backend/marketpulse.db && cd backend && alembic upgrade head && python -m app.cli seed --demo

# PostgreSQL: drop/recreate the database, then migrate and seed.
```

The seed function is idempotent: it will not duplicate demo events if they
already exist.

## Toggling the UI flag

`DEMO_MODE=true` in the backend `.env` adds a persistent "demo mode" badge and
enables demo-only backtests. Data-level markers (`is_synthetic`) exist either
way - the flag is not what keeps synthetic data out of real metrics.
