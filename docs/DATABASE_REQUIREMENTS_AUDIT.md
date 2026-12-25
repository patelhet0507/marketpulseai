# MarketPulseAI — Database Requirements & Workload Audit

**Date:** 2026-12-25  
**Scope:** Audit only (no code/schema/data changes).  
**Method:** Static inspection of repository code/config/migrations. No live DB telemetry, no production metrics, no row counts were measured (no instrumentation/DB access in this audit).

## 1. Executive summary
MarketPulseAI uses a **single relational database** (SQLAlchemy ORM, Alembic migrations) with **PostgreSQL required for production** and SQLite allowed for local dev/test. The schema is moderate (44 tables) but several tables are append-heavy (price bars, raw documents/news events, source runs/job executions, notifications/telegram deliveries, audit/alerts). For the current personal/small-team design (1 backend worker process, optional scheduler, low concurrent users), a **small free PostgreSQL instance is plausible** if ingestion scope is controlled and retention/cleanup is enforced. The main risks on free tiers are connection limits, storage growth (market/news/history), and idle suspension/cold starts.

## 2. Existing database architecture (evidence)

| Area | Evidence |
|---|---|
| Backend framework | FastAPI app (`backend/app/main.py`, `create_app()`; `requirements.txt` includes `fastapi>=0.111`, `uvicorn[standard]>=0.30`). |
| DB engine (current/configured) | PostgreSQL in production, SQLite local default. `Settings.database_url` default `sqlite:///.../marketpulse.db`; `is_postgres` property (`backend/app/core/config.py`). Compose uses `postgres:16-alpine` (`docker-compose.yml`). |
| ORM/driver | SQLAlchemy 2.x (`sqlalchemy>=2.0`), psycopg v3 (`psycopg[binary]>=3.2`), Alembic (`alembic>=1.13`) in `backend/requirements.txt`. |
| Migration framework | Alembic (`backend/alembic/`, `backend/alembic.ini`, 14 versions under `backend/alembic/versions/*`). Startup runs `alembic upgrade head` in Render command (project README/docs) and health readiness checks migrations (`/api/health/ready`, `check_migrations`). |
| Connection/pooling | `backend/app/db/session.py`: `pool_pre_ping=True`. Non-SQLite: `pool_size=settings.db_pool_size` (default 3), `max_overflow=settings.db_max_overflow` (2), `pool_timeout=30`, `pool_recycle=1800`, `connect_timeout=10`, Postgres `statement_timeout`/`idle_in_transaction_session_timeout` set via connection options. `SessionLocal` + `get_db()` dependency. |
| Models/base | `backend/app/db/base.py`: `DeclarativeBase`, UUID string PKs (`String(36)`), `TimestampMixin` (`created_at/updated_at`), `JSONType` = JSON with PostgreSQL JSONB variant; naming convention for constraints/indexes. 44 mapped `__tablename__`s across `backend/app/models/*.py`. |
| Transactions | Normal SQLAlchemy session/commit/rollback patterns; ingestion/services commit after work (e.g. `PriceIngestionService` commits; rollback on failure). No explicit distributed transactions. |
| Raw SQL | No `text()`/raw SQL found in `backend/app/services` by grep; SQLAlchemy ORM/ Core expressions used. One custom Alembic migration uses Postgres-safe DDL (`f3a9c8e2b714...`). |
| Background DB usage | Scheduler/worker (`backend/app/workers/scheduler.py`, `run_scheduler`, APScheduler) and ingestion/telegram dispatch jobs read/write DB. API also does sync DB work in request threads/endpoints. |
| Redis/alt storage | Redis optional, used only for distributed rate limiting (`backend/app/core/rate_limit.py`, `REDIS_URL`); in-memory fallback exists. No S3/R2/object storage in code. Files/binaries not stored as blob storage system. |

**Architecture summary:** single Postgres DB is the system of record for auth/users, market reference/prices, ingested news/events, AI predictions/outcomes, notifications/Telegram state, credentials metadata, audit/ops. Redis is optional (rate limits only). No separate queue DB; jobs tracked in DB tables.

## 3. Complete table inventory (from models)

*Row size/growth/read-write are estimates (no live counts). "Account-specific" means row is owned/scoped by a user/account; global means shared market/reference/ops data.*

| Table | Purpose | Est. row size | Growth (est.) | Writes | Reads | Indexes/constraints (evidence) | Retention | Ownership | Sensitivity |
|---|---|---:|---:|---|---|---|---|---|---|
| `users` | Accounts/auth profile/role/owner flags | ~0.5–1 KB | very low | low | med | email unique, role index (`user.py`) | permanent | account-specific | private |
| `provider_credentials` | Encrypted per-account provider keys (masked API) | ~0.5 KB | very low | low | med | unique(user,provider,label), index(user,provider) | permanent | account-specific | private (secret) |
| `refresh_tokens` | Refresh token hashes/family/revocation | ~0.3 KB | low-med | med (login/refresh) | med | unique token_hash, indexes family/user/created | temporary/rotating | account-specific | private |
| `password_reset_tokens` | One-time reset token hashes | ~0.2 KB | low | low | low | unique token_hash, user index | temporary | account-specific | private |
| `watchlists` | User watchlists | ~0.3 KB | low | low | med | user index | permanent | account-specific | private |
| `watchlist_items` | Watchlist instrument membership | ~0.1 KB | low | low | med | unique(watchlist,instrument) | permanent | account-specific | private |
| `notifications` | In-app notifications | ~0.5–1 KB | med (event/alert driven) | med | med | user/created indexes, unique dedup_key | retain/cleanup | account-specific | private |
| `user_settings` | Per-user settings JSON | ~0.5–2 KB | very low | low | med | unique user_id | permanent | account-specific | private |
| `saved_research` | Saved research snapshots | ~1–10 KB | low | low | low | user index | permanent | account-specific | private |
| `review_actions` | Human review actions | ~0.5 KB | low | low | low | event index | permanent (audit) | internal/global | internal |
| `audit_logs` | Security/admin audit trail | ~0.5–1 KB | low-med | med on auth/admin actions | low | created/user indexes | retain (long) | global (actor-linked) | internal/sensitive |
| `api_tokens` | API key hashes/scopes | ~0.3 KB | low | low | low | unique token_hash, user index | permanent until revoked | account-specific | private |
| `exchanges` | Exchange reference data | ~0.5 KB | very low | low | med | code unique | permanent | global | public/reference |
| `instruments` | Instrument master | ~0.7–2 KB | low (curated) | low | high | unique(exchange,ticker), ticker/name indexes | permanent | global | public/reference |
| `instrument_listings` | Listing mappings | ~0.3 KB | low | low | med | unique(instrument,exchange,ticker) | permanent | global | public/reference |
| `price_bars` | OHLCV bars | ~0.2–0.4 KB | **high** (main driver) | med-high (ingest) | high | unique(instrument,interval,timestamp), instrument+time index | long/permanent | global | public/market |
| `price_provider_runs` | Price ingest run audit | ~0.4 KB | med | med (per fetch) | med | provider/started, instrument/started indexes | retain/cleanup | global | internal |
| `price_data_issues` | Rejected/suspect price rows | ~0.5–2 KB | low-med | low-med | low | instrument/created index | retain | global | internal |
| `market_calendars` | Exchange calendar rows | ~0.2 KB | low (yearly) | low | med | unique(exchange,calendar_date) | permanent | global | public/reference |
| `sources` | Ingestion source config/state | ~1–3 KB | very low | low-med | med | key unique | permanent | global/admin | internal |
| `source_runs` | Per-source ingestion run metrics | ~0.5–1 KB | med-high | med (per run) | med | source/started, started index | retain/cleanup | global | internal |
| `ingestion_jobs` | Queue-like ingestion job rows | ~0.5 KB | med | med | med | source/status indexes | retain/cleanup | global | internal |
| `raw_documents` | Raw ingested docs/payload JSON | ~1–20 KB | **high** | med (ingestion) | med | unique(source,external_id), source index | retain/archive | global | internal/public-source |
| `news_events` | Normalized news/event records | ~1–5 KB | **high** | med | high | published/ticker indexes, raw_document_id index | retain | global | internal/public-source |
| `event_clusters` | Event dedup/cluster | ~0.5 KB | med | med | med | unique canonical_fingerprint | retain | global | internal |
| `event_entity_mentions` | Entity mention evidence | ~0.3 KB | med | med | med | event index, unique(event,entity) | retain | global | internal |
| `event_entities` | Event-to-instrument links | ~0.2 KB | med | med | high | unique(event,instrument), indexes | retain | global | internal |
| `event_relationships` | Event graph edges | ~0.3 KB | low-med | low-med | med | unique(from,to,type), indexes | retain | global | internal |
| `model_registry` | Model metadata | ~0.5 KB | low | low | med | (no extra index shown) | permanent | global | internal |
| `predictions` | Model predictions | ~0.7–2 KB | med | med | high | instrument/predicted, model indexes | retain | global (research) | internal |
| `prediction_outcomes` | Outcome labels for predictions | ~0.4 KB | med | med | med | unique(prediction,horizon), prediction index | retain | global | internal |
| `experiment_runs` | ML experiment runs | ~1–5 KB | low-med | low-med | low | job index | retain | global | internal |
| `datasets` | Dataset metadata | ~1–3 KB | low | low | low | — | retain | global | internal |
| `ml_jobs` | ML job queue/status | ~0.5–1 KB | low-med | low-med | low | status/created indexes | retain/cleanup | global | internal |
| `ml_workers` | Worker registration/heartbeat | ~0.3 KB | low | med (heartbeat) | low | — | temporary/rolling | global | internal |
| `job_executions` | Scheduler/job execution history | ~0.5–1 KB | med | med | med | job_name/started, status/started, started | retain/cleanup | global | internal |
| `operational_alerts` | System alerts/dedup | ~0.5 KB | low-med | low-med | med | dedup_key unique, severity/status | retain | global | internal |
| `scheduler_leases` | Scheduler lease row(s) | ~0.2 KB | very low | med (heartbeat) | med | name PK | rolling | global | internal |
| `telegram_links` | Linked Telegram chats to account | ~0.3 KB | low | low | med | unique(user,chat), chat index | permanent until unlink | account-specific | private |
| `telegram_bot_configs` | Per-user personal bot config (encrypted token hash/meta) | ~0.3 KB | very low | low | low | user unique | permanent | account-specific | private/secret |
| `telegram_link_codes` | One-time link codes | ~0.2 KB | low | low | low | code_hash unique, user index | temporary | account-specific | private |
| `telegram_identities` | Verified Telegram numeric identity per account | ~0.3 KB | low | low | med | user unique, tg user unique, status index | permanent | account-specific | private |
| `telegram_verifications` | One-time verification codes | ~0.2 KB | low | low | low | user/tg/code_hash indexes | temporary | account-specific | private |
| `telegram_memberships` | Group membership/invite state | ~0.3 KB | low | low | med | user unique, tg user index | permanent/rolling | account-specific | private |
| `telegram_group_deliveries` | Group notification queue rows | ~0.5–1 KB | med (notifications) | med | med | unique dedup_key, status/next_attempt index | retain/cleanup | global (fan-out) | internal (must be community-safe only) |
| `telegram_preferences` | Per-user Telegram notification prefs | ~0.5 KB | low | low | med | user unique | permanent | account-specific | private |
| `telegram_deliveries` | Per-chat delivery queue rows | ~0.5–1 KB | med | med | med | unique(chat,dedup), status/next_attempt index | retain/cleanup | account-scoped by link_id | private metadata |

**Rapid-growth tables (by design):** `price_bars`, `raw_documents`, `news_events`, `source_runs`, `job_executions`, `telegram_deliveries`/`telegram_group_deliveries`, `notifications`, `predictions`/`prediction_outcomes` (moderate). 

## 4. Workload analysis (estimates; no live metrics)

### Current observed/configured workload
- **No runtime metrics observed** (no APM/DB counters in repo). 
- Config defaults (`backend/app/core/config.py`): ingestion every 30 min, evaluation 60 min, price refresh 1440 min (daily), scheduler disabled by default, rate limit 240/min global + 10/min auth. 
- Pool defaults: 3 + 2 overflow = 5 backend connections max per process (`config.py`, `db/session.py`).
- Docker compose runs one `backend` and optional `scheduler` profile (separate process) (`docker-compose.yml`).

### Estimated workload based on implementation (assumptions)
**Assumptions (explicit):** 1 backend process (`--workers 1` as recommended), 1 optional scheduler process, ~10-30 active instruments, 5-15 enabled sources, 1-20 human users, low traffic (<5 concurrent API users), no high-frequency websocket tick persistence enabled by default (`ANGELONE_STREAM_ENABLED=false`).

| Metric | Estimate | Basis |
|---|---:|---|
| Avg DB reads/min | 10-60 | API page loads + auth checks + scheduler polls; small user base |
| Avg DB writes/min | 1-20 | Mostly during ingestion/scheduler runs; otherwise low |
| Peak reads/min | 100-300 | dashboard refresh bursts, ingestion window + API |
| Peak writes/min | 30-150 | ingest run writing source_runs/raw_documents/news_events/price_bars/notifications |
| Background query frequency | every 30s-30min depending job | scheduler settings (`ingestion_interval_minutes=30`, evaluation 60, dispatch intervals 15-30s) |
| Market ingestion | daily by default (`price_refresh_interval_minutes=1440`) | config; manual fetch endpoint exists |
| News ingestion | every 30 min when scheduler enabled | config |
| Scheduled jobs | several (ingest/eval/dispatch/scan) | scheduler/worker modules exist; exact active jobs depend runtime config |
| Concurrent API requests | low (1-10) | personal app |
| DB connections (backend) | up to 5 | pool_size 3 + overflow 2 |
| DB connections (scheduler, if separate) | up to 5 | same settings/process model |
| Simultaneous users | 1-20 expected | personal/research platform |
| Read vs write | **read-heavy overall**, write bursts during ingestion/dispatch | typical CRUD/read APIs + periodic ingest |

### Future projected workload
- If Angel One WS streaming is enabled and ticks are persisted frequently (not default now), `price_bars`/quote snapshots and provider runs could become write-heavy. Current code stores candles via fetch flow; WS manager caches latest ticks in memory (`AngelOneStreamManager.latest_ticks/_latest`) rather than persisting every tick.
- More instruments/sources/users linearly increase reads; ingestion retention drives storage.

## 5. Storage requirements (estimates)

### Assumptions
- PostgreSQL row overhead + indexes roughly 2.5x raw row data (rule-of-thumb; actual varies).
- Small reference data: exchanges/instruments/listings/calendars < 50 MB.
- Price bars: ~250 bytes/row including index overhead.
- Raw docs + news events: ~3 KB average combined indexed storage per ingested item (high variance due to JSON payloads/text).
- Notifications/telegram deliveries/job runs/audit: small unless high volume.
- No object storage used; all in Postgres.

### Scenarios (12-month projection)
| Scenario | Assumed volume | 1 mo | 3 mo | 6 mo | 12 mo |
|---|---|---:|---:|---:|---:|
| **A. Personal/low (recommended starting point)** | 30 instruments x 1 daily bar = 900 bars/mo; 2,000 news/docs per mo; light jobs/notifications | ~0.05-0.2 GB | ~0.15-0.5 GB | ~0.3-1.0 GB | ~0.6-2.0 GB |
| **B. Moderate research** | 150 instruments x daily + occasional intraday (20k bars/mo); 10k news/docs per mo; regular eval/alerts | ~0.2-0.8 GB | ~0.6-2.0 GB | ~1.2-4.0 GB | ~2.5-8.0 GB |
| **C. Aggressive (not current default)** | many instruments/intraday + high-frequency news + no cleanup | 1+ GB/mo | 3+ GB | 6+ GB | 12+ GB (free tiers likely exceeded) |

**Initial deployment:** <100 MB (schema + seed/reference rows + empty history).

**Main storage drivers:** `price_bars` (if intraday/high instrument count), `raw_documents` JSON payloads, `news_events` text/metadata, `source_runs`/`job_executions` logs. 

**Retention recommendation:** keep reference/user/audit permanently; keep raw payloads/prices/news per defined window (e.g. 6-24 months) or archive; periodically prune `source_runs`, `job_executions`, old delivery rows, expired tokens/reset codes.

## 6. Performance requirements

| Requirement | Assessment (evidence/estimate) |
|---|---|
| PostgreSQL compatibility | Required in production (`is_postgres`, psycopg, JSONB variant, Postgres-specific migration path). Version: **Postgres 14+ recommended; 16 validated by compose** (`postgres:16-alpine`). |
| Minimum RAM/CPU | Minimum viable: **0.5-1 GB RAM, shared 1 vCPU** for small personal workload. Comfortable: 1-2 GB RAM. (Estimate; no benchmark.) |
| Max concurrent connections | App needs ~5 per process; with backend+scheduler = ~10. Free tiers with 20-60 connections are acceptable if pooled. |
| Pooling | Required on small tiers; app already uses small pool (3+2). External pooler (PgBouncer/Neon pooler) helpful. |
| Query performance | Low-latency simple indexed lookups (by PK, user_id, instrument_id+timestamp). No heavy analytics queries observed. |
| Transactions | Yes, standard ACID transactions used. |
| Indexing | Present on key FKs/lookups/unique constraints (see models). Price bars unique(instrument,interval,timestamp)+time index is critical. |
| JSON/JSONB | Yes (`JSONType` JSONB on Postgres). |
| Full-text search | No Postgres FTS/tsvector/pg_trgm extension found. |
| Extensions | None required by migrations/code found (`CREATE EXTENSION` not found). |
| Background workers | Yes (scheduler/worker process) need DB access. |
| Backup/restore | Needed (Neon PITR/branch snapshots recommended). |
| PITR | Recommended before migrations; not strictly required by code. |
| Downtime tolerance | Personal app: moderate tolerance; free-tier sleep/cold start acceptable but impacts webhooks/scheduler. |

## 7. Connection and concurrency requirements
- **Per backend process:** max 5 DB connections (`DB_POOL_SIZE=3`, `DB_MAX_OVERFLOW=2`).
- **Recommended deployment:** 1 backend web process (`--workers 1`) + optionally 1 scheduler process = 10 max connections.
- **API concurrency:** low; FastAPI+SQLAlchemy sync sessions; avoid many uvicorn workers on free DB.
- **Workers:** scheduler/ingest jobs use DB; Telegram webhook handlers use DB.
- **Conclusion:** minimum acceptable **20 connections** (safe), **10** absolute minimum with tight control.

## 8. Security and isolation assessment

| Control | Evidence | Assessment |
|---|---|---|
| User-owned records scoped by user_id | `watchlists/notifications/user_settings/saved_research/api_tokens/refresh_tokens/password_reset_tokens/provider_credentials/telegram_*` have `user_id` and indexes/uniques (`user.py`, `telegram.py`) | Good pattern in schema. |
| Per-account authZ | RBAC (`core/rbac.py`), `AuthContext`/`require_api_key`, owner checks; per-account endpoints use owner context. | Good. |
| Credentials encrypted at rest | `provider_credentials.encrypted_value`, Fernet encryption (`services/credentials.py`, `CREDENTIAL_ENCRYPTION_KEY`). Telegram bot token encrypted (`telegram_bot_configs`). | Good (requires key set). |
| Passwords hashed | `password_hash` on users (`app/core/security.py`/auth services). | Good. |
| Secrets not plaintext in API | masked hints for credentials; bot token not returned. | Good by code inspection. |
| Telegram identity binding | `telegram_identities` unique user/tg id; membership/invite bound to user+telegram_user_id; join approval checks numeric ID (`services/telegram_commands.py`). | Good (per current implementation). |
| Account isolation in shared data | market/news global; private tables user-scoped. Needs ongoing care in queries. | Mostly good; audit recommended with tests. |
| DB TLS | depends on provider `DATABASE_URL` sslmode (Neon supports). | Must configure. |
| Least-privilege DB role | not enforced in code; infra responsibility. | Manual. |
| Risks/gaps | no DB row-level security (app-level only); no evidence of per-row encryption beyond credentials/tokens; audit logs contain metadata (should not contain secrets); free-tier DB creds management is manual. | Medium (manageable for personal app). |

## 9. Optimization opportunities (no unnecessary infra)
1. **Retention/cleanup jobs** for `source_runs`, `job_executions`, `telegram_deliveries`, `telegram_group_deliveries`, expired `telegram_verifications/link_codes/password_reset_tokens/refresh_tokens`, old `raw_documents` payloads. (High value on free tiers.)
2. **Control ingestion scope** (instrument/source count, intervals) — biggest lever.
3. **Avoid intraday/tick persistence by default** (already default). Keep WS latest-ticks in memory unless needed.
4. **Prune raw payloads**: keep normalized `news_events`, drop/archive large `raw_documents.raw_payload` after processing window.
5. **Ensure indexes exist for common filters** (most key ones exist: price_bars instrument+timestamp, user_id indexes). Monitor slow queries.
6. **Connection discipline:** keep 1 uvicorn worker, small pool, optional Neon pooler.
7. **Cacheable reads:** market coverage/status can be short-cached in-process/Redis (Redis optional already).
8. **No partitioning now**; revisit only if `price_bars`/events grow large.

## 10. Minimum acceptable free-tier specifications
- **PostgreSQL:** 14+ (16 preferred), standard Postgres (not MySQL-only).
- **Storage:** >= 0.5 GB free (absolute minimum for pilot); **1-3 GB preferred** for 12-month low usage.
- **RAM/CPU:** >= 0.5 GB RAM / shared CPU.
- **Connections:** >= 20 direct or pooled connections.
- **Compute/ops limits:** enough for always-on small API + scheduled ingest bursts (or accept sleep). If compute-hour capped, must support ~750 hrs/month for always-on; otherwise sleep is a limitation.
- **Data transfer:** >= 1-5 GB/month.
- **Backups:** at least daily backup/snapshot; PITR preferred.
- **Region:** India or Singapore preferred (lower latency to user/Angel One India); US acceptable if necessary.
- **TLS:** required.
- **Production use:** allowed on free tier.
- **Credit card:** preferred not required.
- **Restrictions to check:** sleep after inactivity (affects Telegram webhook/scheduler), row/storage cap, connection cap, egress cap, one-project limit.

## 11. Database migration complexity
- **Low-medium.** Standard SQLAlchemy/Alembic Postgres schema. 14 migrations, one Postgres-specific fix already applied (`f3a9c8e2b714`). 
- Move steps: provision Postgres, set `DATABASE_URL`, run `alembic upgrade head`, run seed/bootstrap, restore data if migrating existing DB (pg_dump/pg_restore or Neon import). 
- Risks: migration ordering/history (must deploy code matching migrations), data volume transfer for price/news tables, downtime during cutover.

## 12. Risks and limitations
- No measured production row counts/query rates (estimates only).
- Free tiers may sleep (bad for webhooks/scheduler) or enforce hard storage/compute caps.
- `raw_documents.raw_payload` JSON can bloat storage.
- App-level multi-tenancy (no Postgres RLS) relies on correct query scoping.
- Two processes (web+scheduler) can double DB connections.
- Angel One/Telegram features add external dependencies but DB impact is small unless event volume grows.

## 13. Final database requirements checklist
- [ ] PostgreSQL 14+/16 managed instance
- [ ] `DATABASE_URL` with SSL
- [ ] >=1 GB storage (prefer 3 GB) for low 12-month use
- [ ] >=20 connections (or pooler)
- [ ] Small pool in app (`DB_POOL_SIZE=3`, `DB_MAX_OVERFLOW=2`)
- [ ] Backups enabled
- [ ] Alembic migrations applied before app start
- [ ] Retention/cleanup plan for runs/deliveries/raw payloads
- [ ] No secrets in plaintext; encryption key set
- [ ] Region near India/Singapore preferred

## What MarketPulseAI Actually Needs

**Minimum required (personal/low-usage, evidence-based estimate):**
- **Database engine:** PostgreSQL 14+ (16 preferred), SQLAlchemy/psycopg compatible; SQLite only dev/test.
- **Storage:** 0.5 GB minimum now; **1-2 GB recommended for 12 months** at low volume; more if intraday/news retention grows.
- **RAM/CPU:** 0.5-1 GB RAM, shared vCPU (small managed Postgres).
- **Connections:** 10 minimum, 20 recommended (app uses 5/process; 1 web + 1 scheduler = 10).
- **Monthly compute capacity:** enough for light always-on API + periodic ingest (roughly low hundreds of CPU-minutes/month; exact depends on provider model). If provider suspends on idle, webhooks/scheduler are affected.
- **Monthly operations:** not instrumented; estimated low (tens/hundreds of thousands simple queries/month at personal usage), not millions unless ingestion scaled up.
- **Data transfer:** <1-5 GB/month expected.
- **Backups:** daily automated backup minimum; PITR/snapshots preferred before migrations.
- **Region:** India (Mumbai) or Singapore preferred; any low-latency region acceptable.
- **Other essentials:** SSL, JSONB support, no extensions required, Alembic migrations, connection pooling support.

**Evidence references (key):** `backend/app/core/config.py`, `backend/app/db/session.py`, `backend/app/db/base.py`, `backend/app/models/*.py`, `backend/alembic/versions/*`, `backend/app/core/rate_limit.py`, `docker-compose.yml`, `backend/requirements.txt`, `backend/app/services/market_data.py`, `backend/app/workers/scheduler.py`.
