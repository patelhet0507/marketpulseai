# First vertical slice - delivery report

The requested slice was: a real news event collected, stored, associated with a
stock, processed by an AI model, saved as a prediction, displayed in the
dashboard - plus a Colab notebook retrieving a test job and submitting a result.

## 1. Implemented files (grouped)

```
backend/
  app/main.py, api/router.py, api/deps.py
  api/routes/       health, overview, events, markets, predictions, accuracy,
                    backtests, ml, sources, user
  core/             config, logging, security, rate_limit, errors
  db/               base, session, seed
  models/           market, sources, events, ai, user  (25 tables)
  schemas/          common, market, events, predictions, ml, user, backtest, overview
  connectors/       base, registry, rss, gdelt, sec_edgar, india_exchanges,
                    prices, finnhub, alpha_vantage, macro, social, industry,
                    international
  ai/               base, registry, baseline, finbert, deberta, qwen,
                    xgboost_model, ensemble, features
  services/         ingestion, event_processing, dedup, entities, sentiment,
                    taxonomy, predictions, outcomes, market_data, market_snapshot,
                    accuracy, metrics, backtest, colab, notifications, audit,
                    serializers
  workers/scheduler.py
  cli.py
  alembic/            env.py + initial migration (30+ tables/indexes)
  tests/             10 test modules
frontend/
  src/lib/           api client, types, utils, constants, push
  src/components/    layout, ui primitives, common, events, predictions,
                     research, charts
  src/pages/         16 required pages + event detail + not-found
  src/hooks/         useApi, useAction, usePolling
  public/            manifest, service worker, FCM worker template, icons
  src/**/*.test.tsx   component/utility tests
notebooks/
  00..10             eleven runnable notebooks
  sample_data/       clearly-labelled synthetic CSVs
  generate_notebooks.py, validate_notebooks.py
adapters/ai-studio-node/   optional proxy-only Node adapter
docs/ + README.md
```

## 2. Working features demonstrated

- **Real ingestion:** the Economic Times markets RSS connector fetched 8 live
  documents and created 8 events with preserved source URLs and timestamps.
  GDELT is implemented but returned `429 Too Many Requests` from this
  environment - recorded as a failed run, not hidden. SEC EDGAR requires a real
  contact in `SEC_USER_AGENT`.
- **Storage & provenance:** raw documents, normalized events, entity links,
  dedup hashes, source runs and audit entries.
- **Stock association:** alias/name/ticker matching with role and relevance;
  a mention alone does not create a subject-level impact.
- **AI prediction:** the baseline heuristic produces validated structured
  output (probabilities sum to 1, direction consistent), stored immutably with
  model version and input hash. Optional FinBERT/DeBERTa/Qwen/XGBoost/ensemble
  adapters return unavailability reasons instead of fake output.
- **Dashboard:** all 16 pages implemented against the real API, with loading,
  error and empty states, demo-data banners, PWA manifest/service worker.
- **Colab job exchange:** queue → claim (lease) → heartbeat → validated result
  submission → idempotent replay → conflict on different result, exercised by
  automated tests.
- **Evaluation:** outcome lifecycle with benchmark-adjusted returns, synthetic
  refusal, accuracy leaderboard, chronological backtesting with embargo.

## 3. Test results (recorded at delivery time)

| Suite | Command | Result |
|---|---|---|
| Backend | `cd backend && python -m pytest -q` | **51 passed** |
| Frontend types | `cd frontend && npm run typecheck` | **clean** |
| Frontend build | `cd frontend && npm run build` | **success** (1650 modules) |
| Frontend tests | `cd frontend && npm test` | **6 passed** (3 files) |
| Notebook smoke | `cd notebooks && python validate_notebooks.py` | **4/4 executed cleanly** (02, 03, 07, 08 on sample data) |
| Migration | included in backend tests | `alembic upgrade head` creates all required tables |

These counts come from the runners above, not from marketing copy.

**Browser smoke test:** the production frontend build was served against the
running FastAPI backend and all 16 routes were opened in a real browser. Every
page rendered with API data, and the Apple stock page mounted the
Lightweight-Charts canvases. One bug was found this way (a 500 on
`/api/ml/models` because `ModelOut` lacked ORM mode); it was fixed, verified in
the browser, and covered by a regression test.

## 4. Missing credentials / access

| Capability | Missing |
|---|---|
| SEC EDGAR | Real contact in `SEC_USER_AGENT` (currently a placeholder) |
| Finnhub, Alpha Vantage, FRED | API keys |
| X, Reddit | API/OAuth credentials |
| NSE/BSE and international exchanges | Authorized data endpoints/licences |
| Yahoo prices | Opt-in (`ENABLE_YAHOO_PRICES`), unofficial endpoint |
| FCM push | Firebase web config + service account |
| FinBERT/DeBERTa/Qwen/XGBoost | `requirements-ml.txt` + model artifacts (+ GPU for fine-tuning) |

The app degrades gracefully and reports these as unavailable.

## 5. Remaining milestone work

- **M3:** verify GDELT once rate limits allow; configure a real SEC contact;
  obtain exchange access if desired.
- **M7:** execute the ML notebooks on real data/GPU and record actual metrics.
- **M8/M9:** accumulate real evaluated outcomes, then run backtests and live
  shadow testing for a meaningful sample.
- **M10:** deploy, configure FCM, test push on a device, tighten CSP and review
  dependency advisories.
- Import a fuller exchange symbol master for whole-market entity coverage
  (the starter universe is intentionally small).

## 6. Reproduce

```bash
cd backend
alembic upgrade head
python -m app.cli seed --demo
uvicorn app.main:app --port 8000

# another terminal
cd frontend
npm run dev
# open http://localhost:5173
```

Real ingestion without credentials:

```bash
cd backend
python -m app.cli collect --source et-markets-rss --since-hours 48 --limit 8
```

## 7. Honesty notes

- No real historical model performance has been measured; none is claimed.
- Demo prices/events/predictions are synthetic and marked as such.
- Exchange and social coverage is not claimed where integrations are
  restricted or unavailable.
- The system does not trade.
