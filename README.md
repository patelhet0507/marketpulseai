# MarketPulse AI

Personal, global financial-intelligence and AI research terminal. It collects
financial news and official disclosures, links them to listed companies,
produces **structured, uncalibrated research predictions**, tracks outcomes
scientifically and compares models - with **no automated trading**.

> Research tool only. Not investment advice. No brokerage connection, no order
> execution. Predictions are probabilistic research outputs and are labelled
> uncalibrated unless a calibration artifact has been verified server-side.

---

## What is actually implemented

| Area | Status |
|---|---|
| FastAPI backend, SQLAlchemy 2 models, Alembic migration, PostgreSQL/SQLite | Implemented |
| Source registry + provider adapter interface (fetch/normalize/validate/dedupe/health/rate-limit) | Implemented |
| Real keyless ingestion: GDELT DOC API, public RSS/Atom feeds (news & regulators), SEC EDGAR filings, Frankfurter FX, ClinicalTrials.gov | Implemented (see source matrix) |
| Event pipeline: UTC normalization, original timestamp preservation, content hash + near-duplicate detection, taxonomy, novelty, entity/relationship graph | Implemented |
| CSV import for instruments and OHLCV prices (fully free data path) | Implemented ([docs](docs/CSV_IMPORT.md)) |
| Provider reliability bookkeeping: outcomes, HTTP status, records received/accepted/rejected, 429 backoff, freshness, availability | Implemented |
| Instrument master with lifecycle status, asset type, provider symbols, cross-listings and parent/subsidiary links | Implemented ([docs](docs/INSTRUMENT_MASTER.md)) |
| Market-data quality: OHLCV validation, auditable rejected rows, staleness, missing business days, suspect bars | Implemented |
| Event mapping classes (DIRECT/INDIRECT/SECTOR_LEVEL/MARKET_WIDE/UNVERIFIED) with confidence and evidence | Implemented |
| Human review queue with append-only audit history | Implemented |
| AI inference architecture: baseline heuristic, FinBERT, DeBERTa, Qwen, XGBoost, ensemble adapters | Implemented; heavy adapters need optional deps/artifacts |
| Immutable predictions + separate outcomes, benchmark-adjusted abnormal returns | Implemented |
| Prediction lifecycle (PREDICTED / WAITING / OUTCOME_AVAILABLE / EVALUATED / EXPIRED / INVALIDATED) with reason-preserving terminal states | Implemented |
| Outcome maturity engine on exchange trading calendars (weekends/holidays, India & US independently, idempotent) | Implemented |
| Traceable outcomes (source bar IDs, adjusted-price consistency, benchmark alignment) | Implemented |
| Evidence-based evaluation with sample-size gating, calibration, error distributions and status vocabulary | Implemented |
| Disclosure-first model comparison and reproducible experiment records | Implemented |
| Chronological backtesting with embargo and leakage guards | Implemented |
| Google Colab pull-based job exchange (leases, heartbeats, idempotent results) | Implemented |
| 11 research notebooks + clearly-labelled synthetic sample data | Implemented |
| React/TypeScript/Vite/Tailwind/shadcn-style dashboard, 16 pages, TradingView Lightweight Charts, PWA | Implemented |
| Web push via FCM | Code path implemented; requires Firebase credentials to deliver |
| NSE/BSE/international exchange feeds | Architecture only - authorized endpoint required |
| Redis/Celery scale-out | Documented extension, not required |

Coverage is never claimed without a working integration. See
[`docs/DATA_SOURCES_AND_QUOTAS.md`](docs/DATA_SOURCES_AND_QUOTAS.md).

---

## Architecture

```
                    +------------------------------+
   providers  --->  |  Connector adapters          |
 (GDELT, RSS,       |  fetch/normalize/validate/   |
  SEC, exchanges)   |  dedupe/health/rate-limit    |
                    +--------------+---------------+
                                   |
                    +--------------v---------------+
                    | Event processing engine      |
                    | UTC normalize, preserve raw  |
                    | hash + near-dup, classify,   |
                    | entity/relationship graph    |
                    +--------------+---------------+
                                   |
              +--------------------+--------------------+
              |                                         |
  +-----------v-----------+                 +-----------v------------+
  | AI inference engine   |                 | Market data adapter    |
  | interchangeable models|                 | OHLCV, calendars,      |
  | validated JSON output |                 | corporate actions      |
  +-----------+-----------+                 +-----------+------------+
              |                                         |
  +-----------v-----------------------------------------v------------+
  | PostgreSQL: events, predictions (immutable), outcomes, registry  |
  +-------------------------------+----------------------------------+
                                  |
             +--------------------+---------------------+
             |                                          |
  +----------v-----------+                  +-----------v-----------+
  | FastAPI REST API     |<--- pull jobs ---| Google Colab / local  |
  | /api/...             |                  | research workers      |
  +----------+-----------+                  +-----------------------+
             |
  +----------v-----------+
  | React PWA dashboard  |
  +----------------------+
```

Full details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Quickstart (development)

### 1. Backend

```bash
cd backend
python -m venv .venv            # optional
pip install -r requirements.txt
cp ../.env.example .env         # edit as needed

# PostgreSQL (recommended) or SQLite for local dev:
docker compose -f ../docker-compose.yml up -d postgres
# DATABASE_URL=postgresql+psycopg://marketpulse:marketpulse@localhost:5432/marketpulse

alembic upgrade head
python -m app.cli seed --demo   # reference data + clearly-labelled demo data
uvicorn app.main:app --reload --port 8000
```

API docs: <http://localhost:8000/docs> · Health: `/api/health`.

### 2. Frontend

```bash
cd frontend
npm install
cp .env.example .env           # VITE_API_BASE_URL=http://localhost:8000/api
npm run dev                    # http://localhost:5173
```

For multi-user setups, sign in on `/login` (or `/register`; self-service
registration is enabled by default). Sessions use HttpOnly cookies with short-lived
in-memory access tokens and double-submit CSRF; personal API keys and active
sessions are managed in **Settings → Account & security**. Legacy single-user
deployments can still paste `API_KEY` into **Settings → API access** (sent as
`X-API-Key`).

### 3. Research notebooks

Open [`notebooks/`](notebooks) in Google Colab or Jupyter. Start with
`00_environment_and_connectivity.ipynb`. See [`docs/COLAB.md`](docs/COLAB.md).

---

## Configuration

All backend settings are environment variables; see
[`.env.example`](.env.example) and `backend/app/core/config.py`.

Key variables:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL in production; SQLite allowed for dev/tests |
| `AUTH_SECRET_KEY` | Required in production; signs access/refresh JWTs (32+ random bytes) |
| `REGISTRATION_ENABLED`, `AUTH_REQUIRE_ACTIVATION`, `PASSWORD_RESET_ENABLED` | Account lifecycle switches (registration on by default; recovery off by default) |
| `TRUSTED_HOSTS`, `CORS_ORIGINS`, `TRUST_PROXY_HEADERS`, `MAX_REQUEST_BODY_BYTES` | Host/CORS/transport hardening |
| `REDIS_URL`, `RATE_LIMIT_*` | Multi-instance Redis rate limiting and per-tier limits |
| `API_KEY` | Legacy dashboard API key (`X-API-Key`) |
| `EXPERIMENT_TOKEN` | Bootstrap Colab worker token (prefer hashed DB tokens) |
| `SEC_USER_AGENT` | Descriptive UA with a real contact for SEC EDGAR |
| `FINNHUB_API_KEY`, `ALPHA_VANTAGE_API_KEY`, `FRED_API_KEY`, `X_BEARER_TOKEN`, `REDDIT_*` | Optional providers |
| `ENABLE_YAHOO_PRICES` | Opt in to the unofficial delayed Yahoo chart endpoint |
| `FCM_*` | Firebase Cloud Messaging for push delivery |
| `DEMO_MODE` | Labels synthetic demo data in the UI |

Secrets live only in server environment variables (or a secret manager). The
frontend gets only `VITE_*` public values.

---

## Testing

```bash
# Backend: full suite (unit, API integration, connectors mocked, provider
# reliability, dedup, entities/mapping, predictions, outcomes, backtest leakage,
# Colab lifecycle, notifications, migrations)
cd backend
python -m pytest -q

# Frontend: component + utility tests
cd frontend
npm test
npm run typecheck
npm run build
```

Test counts are printed by the runners; they are not hardcoded in this README.

---

## Project layout

```
marketpulseai/
├── backend/                 FastAPI app, models, connectors, services, Alembic, tests
│   ├── app/
│   │   ├── ai/              interchangeable inference adapters
│   │   ├── api/routes/      REST endpoints
│   │   ├── connectors/      provider adapters + price providers
│   │   ├── core/            config, logging, security, rate limit, errors
│   │   ├── db/              base, session, seed
│   │   ├── models/          SQLAlchemy models
│   │   ├── schemas/         Pydantic contracts
│   │   ├── services/        ingestion, events, predictions, outcomes, backtest, colab, notifications
│   │   └── workers/         APScheduler jobs
│   ├── alembic/             migrations
│   └── tests/
├── frontend/                React + TS + Vite + Tailwind PWA
├── notebooks/               11 runnable research notebooks + synthetic sample data
├── adapters/ai-studio-node/ Optional Node adapter for Google AI Studio (proxy only)
├── docs/                    architecture, API, sources, security, research protocol, milestones
└── docker-compose.yml       PostgreSQL + Redis (optional)
```

---

## Scientific honesty rules encoded in the system

- Probabilities are **not** treated as calibrated without a verified calibration
  artifact (`is_calibrated` is false by default and worker claims are ignored).
- The same event is never counted twice across train/validation/test; an embargo
  protects overlapping horizons.
- A company mention does not automatically imply stock impact: entities store
  role and relevance, and only subjects/high-relevance entities are scored.
- Delayed sources are never presented as real-time.
- Synthetic demo data is flagged everywhere and excluded from real evaluation.
- Directional accuracy is never equated with profitability.

See [`docs/RESEARCH_PROTOCOL.md`](docs/RESEARCH_PROTOCOL.md).

## Research validation

The Accuracy Tracker is the research dashboard: it shows the prediction
lifecycle, per-model/horizon metrics (only above the minimum sample size),
calibration diagnostics, error distributions, breakdowns by market/sector/event
category/horizon, a model comparison table that discloses non-identical
populations, and dataset/benchmark coverage. Metrics come from
`GET /api/research/evaluation`, `/research/model-comparison` and
`/research/lifecycle` - never from hardcoded UI values.

Maturity and evaluation are separate, auditable steps:

```bash
# advance predictions whose future trading session now exists
curl -X POST http://localhost:8000/api/predictions/maturity/run -H "X-API-Key: $API_KEY"
# compute outcomes for matured predictions
curl -X POST http://localhost:8000/api/predictions/evaluate-pending -H "X-API-Key: $API_KEY"
```

A prediction with missing future data stays `WAITING_FOR_OUTCOME`; it is never
classified as neutral. Invalidation requires a reason and is refused after an
outcome exists.

---

## Security & multi-user readiness

Accounts use bcrypt password hashing, signed short-lived access JWTs and
single-use rotating refresh tokens in HttpOnly cookies with CSRF protection.
Roles (`OWNER`, `ADMIN`, `RESEARCHER`, `VIEWER`) grant explicit backend
permissions; watchlists, notifications, preferences, saved research and personal
experiments/keys are scoped per user while global market data stays shared.
Colab worker tokens remain hashed and scoped, now with worker-identity and lease
validation. Rate limiting supports Redis with an explicit in-memory fallback.

Existing single-user `API_KEY` and Colab worker access are preserved; migration
`b3e8f12c9d41` backfills pre-existing records onto a bootstrap OWNER account
without deleting data. Run `alembic upgrade head` before starting the upgraded
backend. See [`docs/SECURITY.md`](docs/SECURITY.md) for the full threat model,
role-permission table, rollback strategy and known limitations (password-reset
email delivery and email verification are architectural hooks only).

## Deployment

Frontend on free static hosting (Vercel/Netlify/Cloudflare Pages), FastAPI on a
low-cost Python host (Render/Fly/Railway), PostgreSQL on a managed provider
(Neon/Supabase), Colab for occasional research. Docker, production env
validation, health/readiness endpoints, hosting limitations and manual steps:
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md). Day-2 operations:
[`docs/OPERATIONS.md`](docs/OPERATIONS.md). Backups and recovery:
[`docs/BACKUP_AND_RECOVERY.md`](docs/BACKUP_AND_RECOVERY.md). Full variable
reference: [`docs/ENVIRONMENT_VARIABLES.md`](docs/ENVIRONMENT_VARIABLES.md).
Google AI Studio constraint: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md#6-domain-https-cors-cookies-and-reverse-proxy).

Optional Telegram intelligence bot (alerts, commands, digests to your own
Telegram chat; disabled until `TELEGRAM_BOT_TOKEN` is set in the backend
environment): [`docs/TELEGRAM_BOT_SETUP.md`](docs/TELEGRAM_BOT_SETUP.md).

## Milestones

Implementation is progressive and honestly tracked:
[`docs/MILESTONES.md`](docs/MILESTONES.md) · First vertical-slice report:
[`docs/VERTICAL_SLICE.md`](docs/VERTICAL_SLICE.md).

## Licence

Personal project. Third-party model and dataset licences must be recorded in
the model registry before use or distribution.
