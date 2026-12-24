# Architecture

MarketPulse AI is a personal research system. It is intentionally boring where
correctness matters (immutable records, explicit provenance) and modular where
experimentation matters (connectors and AI models).

## 1. Runtime components

| Component | Technology | Responsibility |
|---|---|---|
| API | FastAPI + Pydantic v2 | Authenticated REST surface, validation, orchestration |
| Persistence | PostgreSQL (SQLAlchemy 2, Alembic); SQLite for dev/tests | Durable state, JSONB model outputs |
| Workers | APScheduler in-process; optional Redis/Celery | Scheduled collection, outcome evaluation, price refresh |
| Connectors | `app/connectors/*` | One adapter per provider family, common interface |
| Event engine | `services/event_processing.py` | Normalize, deduplicate, classify, link entities |
| AI engine | `app/ai/*` | Interchangeable inference models returning validated JSON |
| Market data | `connectors/prices.py`, `services/outcomes.py` | OHLCV ingestion, benchmark alignment, outcome labels |
| Research bridge | `services/colab.py` | Pull-based job queue with leases and idempotent results |
| Dashboard | React 18 + TypeScript + Vite + Tailwind + shadcn-style primitives | Operator UI, PWA, charting |

The frontend talks to the backend **only** through `/api`. It has no database
access and never sees server secrets.

## 2. Ingestion flow

```
Source registry row
  -> build_connector(source)
  -> fetch_updates(since, limit)          [network, provider-specific]
     -> normalize(raw) -> NormalizedDocument (UTC aware; original timestamp kept)
     -> validate(doc) -> [errors]
     -> deduplicate(batch) by content hash
  -> EventProcessor.process(source, doc)
```

`EventProcessor` performs, in order:

1. Reject disabled sources.
2. Preserve `published_at_original` + `original_timezone`; store UTC `published_at`.
3. Stamp `first_seen_at`.
4. Compute SHA-256 content hash (normalized title + URL + minute of publication).
5. Skip provider items already stored (`source_id`, `external_id` unique).
6. Detect exact duplicates (`news_events.content_hash`) and near duplicates
   (Jaccard similarity over 3-word shingles, 72-hour window, threshold 0.72).
   Duplicates are kept as `raw_documents` with status `duplicate` for provenance.
7. Classify the event with the extensible taxonomy (headline-weighted keywords).
8. Compute novelty = 1 − best recent similarity.
9. Compute evidence quality from source reliability (A-D), URL/summary presence
   and timestamp authenticity.
10. Match companies/tickers against the instrument universe: longest alias wins,
    short tickers only match uppercase, overlapping matches dropped, role and
    relevance recorded.
11. Persist entity rows and a relationship graph (`co_mentioned`,
    `competitor_of`, `supplier_of`, `subsidiary_of`).
12. Eligible events go to the prediction service, then notification policy.

Every step is inside a per-document SAVEPOINT: one bad document cannot corrupt a
batch.

## 3. AI inference contract

Models implement `InferenceModel`:

```python
is_available() -> (bool, reason)
predict(ModelContext) -> AIPredictionOutput
```

`AIPredictionOutput` is a strict Pydantic contract: event category, ticker,
exchange, company, sentiment, direction, impact, three probabilities that must
sum to 1, expected abnormal return, horizon (1/3/5), confidence, evidence
quality, novelty, explanation, source URLs (http(s) only), risk factors and
missing information.

Adapters: baseline heuristic (always available), FinBERT, DeBERTa-v3, Qwen2.5,
XGBoost and ensemble. Heavy adapters report unavailability with a reason; they
never return simulated output. The registry maps DB model rows to adapter keys.
Direction is cross-validated against the dominant probability.

`is_calibrated` is only true when a verified calibration artifact is registered
server-side. A worker's self-reported flag is stored as rejected metadata.

## 4. Immutability and evaluation lifecycle

```
Prediction (immutable snapshot)
   PREDICTED -> WAITING_FOR_OUTCOME -> OUTCOME_AVAILABLE -> EVALUATED
PredictionOutcome (separate row, unique per prediction)
```

- Prediction fields (direction, probabilities, explanation, model version,
  input hash, timestamp) are never updated. The lifecycle status is the only
  mutable field.
- A second evaluation raises a conflict; "force" is intentionally unsupported.
- Outcome computation uses price bars at or before the event time as the
  reference (never future data) and the bar `horizon_days` later.
- Benchmark: NIFTY 50 for India, SPY/S&P 500 for the US, FTSE/Nikkei/DAX where
  mapped. `abnormal_return = stock_return − benchmark_return`; if no benchmark
  exists the raw return is labelled but flagged.
- Synthetic price bars are refused unless explicitly allowed for demo mode, and
  the outcome is then marked synthetic and excluded from real metrics.

## 5. Backtesting protocol

`services/backtest.py`:

- Loads stored predictions joined with stored outcomes (never re-runs a model on
  the future).
- Splits chronologically 70/15/15 with an embargo gap (default 5 days).
- Groups all records of one event into one partition.
- Compares models on the intersection of test keys where possible.
- Computes accuracy, balanced accuracy, precision/recall/F1 (bullish),
  ROC-AUC, PR-AUC, multiclass Brier, ECE, MAE and false positives per day.
- Adds majority-class and always-neutral baselines.
- Persists parameters and metrics as an `experiment_runs` record.
- Refuses synthetic-only history unless demo mode is enabled, and then labels
  the run `data_mode=demo`.

## 6. Colab research bridge

Pull-based queue (`ml_jobs`):

```
PENDING -> CLAIMED (lease) -> RUNNING -> SUCCEEDED | FAILED
                    \-> lease expires -> PENDING (retry)
```

- Workers authenticate with hashed scoped bearer tokens (`api_tokens`);
  frontend JavaScript never receives them.
- `GET /api/ml/jobs/next` atomically claims the oldest pending job
  (`FOR UPDATE SKIP LOCKED` on PostgreSQL).
- Heartbeats update `ml_workers` and can extend the lease.
- Result submission validates every prediction, rejects duplicate/immutable
  predictions, stores the result hash for idempotent replay, and never trusts
  worker calibration claims.
- The production app keeps working without Colab; baseline inference is local.

## 7. Data model (23+ tables)

Required set: `exchanges`, `instruments`, `instrument_listings`, `sources`,
`source_runs`, `raw_documents`, `news_events`, `event_entities`,
`event_relationships`, `price_bars`, `market_calendars`, `model_registry`,
`predictions`, `prediction_outcomes`, `watchlists`, `watchlist_items`,
`notifications`, `experiment_runs`, `datasets`, `ingestion_jobs`,
`user_settings`, `audit_logs`. Supporting: `api_tokens`, `ml_jobs`, `ml_workers`.

UUID primary keys (portable string UUIDs so SQLite dev matches PostgreSQL),
JSONB model/source payloads on PostgreSQL, indexed foreign keys, unique
constraints for provider items, prediction snapshots and outcomes.

## 8. Data reliability, mapping and review

- Every run stores an **outcome** (SUCCESS, NO_NEW_DATA, EMPTY, FAILED,
  RATE_LIMITED, TIMEOUT, MALFORMED, NOT_CONFIGURED, UNAVAILABLE), HTTP status,
  record counts, rate-limit flag, duration and freshness. `last_success_at` only
  advances when records were actually ingested.
- Exponential backoff (or provider `Retry-After`) prevents hammering a 429; the
  polling interval prevents over-polling. Availability is reported separately
  from runtime health.
- Instruments carry lifecycle status, asset type, provider symbols, optional
  parent links and cross-listings. Provider symbols are not identity.
- `price_data_issues` preserves rejected price rows with their original values
  and a reason; suspicious-but-possible bars are stored as SUSPECT with flags.
- Event mappings store a class (DIRECT, INDIRECT, SECTOR_LEVEL, MARKET_WIDE,
  UNVERIFIED), confidence and the lexical evidence that produced them. Ticker
  mentions in body text default to UNVERIFIED.
- `review_actions` is append-only: the server snapshots the original values,
  stores the human decision/correction/reason, and never rewrites the source rows.

## 9. Security boundaries

- External articles, filings and posts are **data**, never instructions. No
  content is executed, and prompts treat it as untrusted.
- Only metadata and permitted summaries are stored; full copyrighted text is
  not.
- URL validation rejects non-http(s) and embedded credentials.
- CORS is origin allowlisted; rate limiting is applied; errors do not leak
  secrets.
- Audit rows record write actions with actor and IP.

## 10. Extension points

- New connector: subclass `BaseConnector`, register the key, add a Source row.
- New event category: add a `CategorySpec` (no migration - categories are text).
- New AI model: implement `InferenceModel`, register an adapter key and a model
  registry row.
- New exchange: add an Exchange row plus an authorized disclosure adapter.
- Scale-out: move APScheduler jobs to Celery workers backed by Redis; the job
  queue semantics stay pull-based for research workers.

## 10b. Telegram intelligence bot

Optional delivery channel over the same notification triggers — no parallel
rules engine. `NotificationService` remains the single place that decides
which events/predictions/provider warnings become notifications (thresholds,
quiet hours, dedup, priorities); a lazy hook mirrors each stored
notification into a per-user `telegram_deliveries` queue row
(`services/telegram_dispatch.py`), and a scheduler job sends due rows via
the Bot API client (`services/telegram_client.py`, httpx). Account linking
is code-based (`telegram_link_codes`, hashed, 10-minute single-use);
commands (`services/telegram_commands.py`) read stored data through existing
services and are scoped to the linked user. Inbound delivery is a
secret-token-authenticated webhook (`POST /api/telegram/webhook`) with
update-id replay and message-age guards, or polling for local development.
Market-movement alerts come from a scheduler scan over stored daily bars
for watchlisted instruments; briefings/digests are generated only when
stored source data exists. See `TELEGRAM_BOT_SETUP.md`.

## 11. What this architecture deliberately does NOT do

- No order placement, brokerage credentials or trading endpoints.
- No bypassing paywalls, logins or anti-bot systems.
- No claim of real-time data where providers are delayed.
- No reinterpretation of a sentiment score as a calibrated probability.
