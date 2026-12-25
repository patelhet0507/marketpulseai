# MarketPulseAI — Neon &rarr; Aiven PostgreSQL Migration

**Objective:** Migrate the existing PostgreSQL database from Neon to Aiven PostgreSQL without losing data, changing application behaviour, breaking authentication, or damaging the existing database.

**Status:** Prepared (Phase 1 audit complete; Phase 2 procedure documented).  
**Awaiting:** Aiven connection string (Phase 3) supplied by you through a secure local environment variable before any target validation or restore.

---

## CRITICAL SAFETY RULES (apply to all phases)

1. Never delete, reset, truncate, or modify the existing Neon database.
2. Never run destructive migrations against either database.
3. Never overwrite production environment variables automatically.
4. Never print database URLs, passwords, API keys, or other secrets.
5. Never commit credentials or generated backup files to Git.
6. Do not change application features or business logic as part of this migration.
7. Do not assume a migration succeeded just because a connection works.
8. Preserve the existing Alembic migration history.
9. Do not run `git reset`, force-push, rebase, or destructive Git operations.
10. Inspect `AGENTS.md` before doing anything (none exists in this repo — confirmed absent).

---

## PHASE 1 — Repository and Database Audit (COMPLETED — read-only)

### 1.1 SQLAlchemy / database configuration

| Item | Finding | Source |
|---|---|---|
| ORM / driver | SQLAlchemy 2.x, psycopg v3 (`psycopg[binary]>=3.1`) | `backend/requirements.txt` |
| Migration framework | Alembic (`alembic>=1.13`) | `backend/requirements.txt`, `backend/alembic.ini` |
| Engine builder | `build_engine(settings)` in `backend/app/db/session.py` | `backend/app/db/session.py` |
| Dialect detection | `database_url.startswith("sqlite")` → SQLite; otherwise PostgreSQL | `backend/app/db/session.py` |
| Connection pool (Postgres) | `pool_size=3`, `max_overflow=2`, `pool_pre_ping=True`, `pool_recycle=1800`, `pool_timeout=30`, `connect_timeout=10` | `backend/app/db/session.py`, `backend/app/core/config.py` |
| Session factory | `sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)` | `backend/app/db/session.py` |
| Dependency injection | `get_db()` generator used via FastAPI `Depends` | `backend/app/db/session.py`, `backend/app/api/deps.py` |
| Statement / idle timeouts | Applied via `SET` on connect (best-effort, never fatal): `statement_timeout`, `idle_in_transaction_session_timeout` | `backend/app/db/session.py` |
| Connection check | `check_database_connection()` runs `SELECT 1` | `backend/app/db/session.py` |
| Echo SQL | `echo_sql` defaults `False` | `backend/app/core/config.py` |

**Max connections per backend process:** `pool_size + max_overflow = 5`. With one web worker plus one optional scheduler/worker process, plan for ~10 concurrent Postgres connections, plus a small margin for admin/psql connections.

### 1.2 Alembic configuration and migration history

| Item | Finding | Source |
|---|---|---|
| Config file | `backend/alembic.ini` (script_location = `alembic`) | `backend/alembic.ini` |
| Env script | `backend/alembic/env.py` — reads `DATABASE_URL` from `app.core.config.get_settings()`, injects into `sqlalchemy.url` | `backend/alembic/env.py` |
| Target metadata | `Base.metadata` from `app.db.base`; all models imported via `import app.models` | `backend/alembic/env.py` |
| Batch mode | `render_as_batch=True` only when dialect is SQLite | `backend/alembic/env.py` |
| Type rendering | `render_item` ensures `JSON` imports `Text` for Postgres | `backend/alembic/env.py` |
| Migration files | 14 version files under `backend/alembic/versions/` | `backend/alembic/versions/` |
| **Alembic head revision** | `e9f8a0b1c2d3` (`e9f8a0b1c2d3_store_pending_group_invite_link.py`) | determined from `down_revision` chain |
| Base / root revision | `fe9f80fe094d` (`fe9f80fe094d_initial_schema.py`, `down_revision=None`) | `backend/alembic/versions/` |

**Migration chain (oldest → newest):**
`fe9f80fe094d` → `1aea4c33d5f4` → `6d1aae669cd4` → `014772aaaeb8` → `b3e8f12c9d41` → `c4d7e91a2b63` → `8a1f2c4d6e90` → `b73e19a4c620` → `d5a91c3f82e6` → `e7b3c9a45d18` → `f3a9c8e2b714` → `c7d4e5f6a8b9` → `d8e6f7a9b0c1` → `e9f8a0b1c2d3` (head).

**Note:** Verify head at migration time with `alembic heads` (run from `backend/`). The restored Aiven database must end at this same revision without running `alembic upgrade` (the schema arrives via `pg_restore`, and Alembic's `alembic_version` table is preserved by the dump).

### 1.3 Database models

| Domain | Tables (evidence) |
|---|---|
| Users / auth / credentials | `users`, `provider_credentials`, `refresh_tokens`, `password_reset_tokens`, `watchlists`, `watchlist_items`, `notifications`, `user_settings`, `saved_research`, `review_actions`, `audit_logs`, `api_tokens` (`backend/app/models/user.py`) |
| Telegram | `telegram_links`, `telegram_bot_configs`, `telegram_link_codes`, `telegram_identities`, `telegram_verifications`, `telegram_memberships`, `telegram_group_deliveries`, `telegram_preferences`, `telegram_deliveries` (`backend/app/models/telegram.py`) |
| Market | `exchanges`, `instruments`, `instrument_listings`, `price_bars`, `price_provider_runs`, `price_data_issues`, `market_calendars` (`backend/app/models/market.py`) |
| Events | `raw_documents`, `news_events`, `event_clusters`, `event_entity_mentions`, `event_entities`, `event_relationships` (`backend/app/models/events.py`) |
| AI / ML | `model_registry`, `predictions`, `prediction_outcomes`, `experiment_runs`, `datasets`, `ml_jobs`, `ml_workers` (`backend/app/models/ai.py`) |
| Sources / jobs / ops | `sources`, `source_runs`, `ingestion_jobs`, `job_executions`, `operational_alerts`, `scheduler_leases` (`backend/app/models/sources.py`, `backend/app/models/operations.py`) |

**Total:** 44 user tables.

### 1.4 Base types / PostgreSQL-specific functionality

| Feature | Implementation | Source |
|---|---|---|
| UUID | Stored as `String(36)` (portable across SQLite/Postgres), NOT native `uuid` | `backend/app/db/base.py` |
| JSON/JSONB | `JSONType = JSON().with_variant(JSONB(), "postgresql")` | `backend/app/db/base.py` |
| Naming convention | Explicit constraint/index naming (`ix_`, `uq_`, `ck_`, `fk_`, `pk_`) | `backend/app/db/base.py` |
| Timestamps | `created_at` / `updated_at` (`DateTime(timezone=True)`) via `TimestampMixin` | `backend/app/db/base.py` |
| Primary key | `id` UUID string via `UUIDPrimaryKeyMixin` | `backend/app/db/base.py` |

### 1.5 Raw SQL / database-specific code

| Location | Usage | Assessment |
|---|---|---|
| `backend/app/db/session.py` | `text("SELECT 1")` health check; `cursor.execute("SET ...")` for timeouts | Read-only / session setup only |
| `backend/app/workers/scheduler.py` | `db.execute(...)` for job claiming (SQLAlchemy Core) | Standard ORM/Core, portable |
| Elsewhere | No `text()` / raw SQL found in services | ORM-based throughout |

**No Neon-specific dependencies.** A single comment in `session.py` references Neon's PgBouncer as a design rationale for applying timeouts via `SET` rather than libpq startup options — this is defensive coding, not a hard dependency on Neon. The same code works on Aiven (standard PostgreSQL).

### 1.6 Database initialization and seeding

| Item | Finding | Source |
|---|---|---|
| Seed script | `backend/app/db/seed.py` — reference data (exchanges, instruments, sources); optional demo mode creates clearly-labelled synthetic events/prices/predictions | `backend/app/db/seed.py` |
| Startup | Render start command: `alembic upgrade head && python -m app.cli seed && uvicorn ...` | project docs / prior context |
| **Migration rule** | Do NOT run `python -m app.cli seed` against a restored production database (could duplicate data). Seed only on fresh/empty databases. | — |

### 1.7 Background workers and scheduler

| Item | Finding | Source |
|---|---|---|
| Scheduler | `backend/app/workers/scheduler.py` — APScheduler (`scheduler_heartbeat`, lease renewal + job recovery) | `backend/app/workers/scheduler.py` |
| Scheduler toggle | `scheduler_enabled: bool = False` (default off); `scheduler_lease_seconds: int = 300` | `backend/app/core/config.py` |
| Redis | Optional, **only** for distributed rate limiting (`REDIS_URL`); in-memory fallback when unavailable/unreachable | `backend/app/core/rate_limit.py`, `backend/app/core/config.py` |
| Object storage | None used (no S3/R2/blob storage in code) | — |

### 1.8 Current database schema summary (from models)

**44 tables** spanning auth, market, events, AI, Telegram, sources, and operations. Key append-heavy tables (largest expected growth): `price_bars`, `raw_documents`, `news_events`, `source_runs`, `job_executions`, `telegram_deliveries`, `telegram_group_deliveries`, `notifications`. All use UUID string primary keys and `created_at`/`updated_at` timestamps.

PostgreSQL version compatibility: production targets PostgreSQL 14+ (16 preferred, matching `postgres:16-alpine` used in local compose). No Postgres extensions are required by migrations/code (`CREATE EXTENSION` not found). JSONB is used natively.

### 1.9 Neon-specific dependencies requiring replacement

None in code. The application connects via a standard `DATABASE_URL` (SQLAlchemy + psycopg). Migration involves:
- Pointing `DATABASE_URL` at the Aiven endpoint (with `sslmode=require`).
- Ensuring Aiven connection limit accommodates ~10 concurrent connections plus admin margin.
- Verifying `pg_stat_statements` is **not** required (not installed/used by app).

---

## PHASE 2 — Migration Preparation (PROCEDURE DOCUMENTED — not executed)

This phase defines **how** the backup/restore will be performed. No commands are executed here, no credentials are stored, and no backup file is created yet.

### 2.1 Tools required (local machine)

- `pg_dump` and `pg_restore` (PostgreSQL client tools, version matching or newer than the source/target server).
- A SQL client (psql or equivalent) able to connect over SSL (`sslmode=require`).
- Access to the Neon connection string (already configured as `DATABASE_URL` in your environment) — kept secret.
- Access to the Aiven connection string (to be supplied by you in Phase 3) — kept secret.

### 2.2 Backup strategy (pg_dump, custom format)

Use a **custom-format dump** (`-Fc`) because it is compressed, selective, and works reliably with `pg_restore` into managed PostgreSQL where superuser access is typically restricted.

**Recommended `pg_dump` options (template — do not run yet):**
- `--format=custom` — compressed custom format, restoreable with `pg_restore`.
- `--no-owner` — do not dump object ownership; avoids failures when the restoring role is not the original owner / not a superuser on Aiven.
- `--no-privileges` (`--no-acl`) — do not dump access privileges; Aiven manages its own grant model.
- `--no-comments` (optional) — skip comments to reduce size.
- `--verbose` — progress information.
- `-f <backup-file>` — output file path (kept **outside Git**, never committed).

**Placeholder command (values come from environment variables only):**
```
pg_dump \
  --format=custom \
  --no-owner \
  --no-privileges \
  --verbose \
  -f marketpulse_<timestamp>.dump \
  "$SOURCE_DATABASE_URL"
```
where `$SOURCE_DATABASE_URL` is the Neon `DATABASE_URL` (already in your environment; never printed here).

**Why these options:**
- `--no-owner` / `--no-privileges`: Aiven managed PostgreSQL typically restricts `CREATEDB`/superuser operations; restoring ownership/ACLs as a non-superuser fails. The application does not rely on object ownership for correct behaviour (schema + data + constraints are what matter).
- Custom format: supports `-1` single-transaction restore and selective table restore if needed.

### 2.3 Backup verification procedure (before restore)

1. List dump contents without restoring:
   ```
   pg_restore --list marketpulse_<timestamp>.dump > dump_contents.txt
   ```
   Review `dump_contents.txt` to confirm expected schema objects (tables, indexes, constraints, `alembic_version`) are present.
2. Verify the dump is non-empty and was created recently (record timestamp).
3. Compute a checksum of the dump file (e.g. `sha256sum marketpulse_<timestamp>.dump`) and record it — used to confirm the same file is restored.
4. Store the dump and `dump_contents.txt` **outside Git** (e.g. a local `backups/` directory or your password-manager-protected storage). Never add them to the repository.

### 2.4 Restore strategy (pg_restore into Aiven)

**Recommended `pg_restore` options (template — do not run yet):**
- `--no-owner` / `--no-privileges` — consistent with dump; match what Aiven allows.
- `-1` — wrap restore in a single transaction (all-or-nothing; safer).
- `--exit-on-error` — stop on first error (do not continue into a partially restored state).
- `--verbose` — progress information.
- `-d "$TARGET_DATABASE_URL"` — target Aiven database.

**Placeholder command (values come from environment variables only):**
```
pg_restore \
  --no-owner \
  --no-privileges \
  --exit-on-error \
  --verbose \
  -1 \
  -d "$TARGET_DATABASE_URL" \
  marketpulse_<timestamp>.dump
```
where `$TARGET_DATABASE_URL` is the Aiven connection string supplied by you in Phase 3 (never printed here).

**Connection parameters:** Append `?sslmode=require` to the Aiven `DATABASE_URL` (or set `PGSSLMODE=require`) because managed PostgreSQL providers require TLS.

### 2.5 Backup file handling (security)

- The backup file **must remain outside Git**. Add `backups/` and `*.dump` to `.gitignore` if not already ignored.
- Never commit the dump, its checksum list, or any file containing connection strings.
- Delete local copies after successful verification/cutover, or store them in an encrypted, access-controlled location.

### 2.6 Connection pool settings vs Aiven connection limit

| Process | Max Postgres connections |
|---|---|
| Backend web (1 worker) | up to 5 (`pool_size 3` + `overflow 2`) |
| Scheduler/worker (1 process, if enabled) | up to 5 |
| Administrative / psql / verification | small margin (2–4) |
| **Planned minimum Aiven connection limit** | **≥ 20** (safe headroom) |

**Action:** When provisioning Aiven, choose a plan with a connection limit of at least 20 (ideally higher to allow future workers). If Aiven's plan offers a lower limit, reduce `db_pool_size`/`db_max_overflow` accordingly (e.g. `pool_size=2`, `max_overflow=1`) and keep `--workers 1`.

### 2.7 What is NOT changed in this migration

- No application code changes.
- No Alembic migration changes.
- No model/schema changes.
- No seed data re-run against the restored DB.
- No Redis changes (Redis is optional and unrelated to Postgres migration).
- No `DATABASE_URL` overwrite (you control when to switch it).

---

## PHASES 3–7 (PENDING YOUR AIVEN CONNECTION STRING)

The following phases are **documented here but not executed** until you supply the Aiven connection string through a secure local environment variable and explicitly authorize each step.

### Phase 3 — Target database validation (pending your input)
Verify Aiven connectivity, SSL, server version, permissions, storage, max connections, required Postgres features, and schema usability — **before** any restore.

### Phase 4 — Restore (pending explicit authorization)
1. Take a fresh Neon backup.
2. Record its timestamp and source Alembic revision.
3. Restore into Aiven via `pg_restore` (single transaction).
4. Verify restored data; do not run seed commands; do not change/delete Neon.

### Phase 5 — Verification (pending restore)
Compare table counts, row counts, indexes, FKs/constraints, Alembic revision, sequence values, and critical records (without printing sensitive data). Run application tests against Aiven. Verify auth, authorization, account isolation, background jobs.

### Phase 6 — Application configuration (pending verification)
Exact `DATABASE_URL` changes for local dev, Render backend, and workers/schedulers. Preserve all non-database env vars. Review pool settings vs Aiven limit. Do not expose `DATABASE_URL` to frontend. Do not switch production traffic automatically.

### Phase 7 — Cutover and rollback (pending authorization)
Checklist: switch to Aiven → verify → roll back to Neon if needed → avoid double-writes → retire Neon only after confirmed stability.

---

## FINAL REPORT STATUS (as of this document)

| Phase | Status |
|---|---|
| Phase 1 — Repository & database audit | **Prepared** (read-only; nothing changed) |
| Phase 2 — Migration preparation | **Prepared** (procedure documented; not executed) |
| Phase 3 — Target validation | **Pending** (awaits your Aiven connection string) |
| Phase 4 — Restore | **Pending** (awaits your explicit authorization) |
| Phase 5 — Verification | **Pending** |
| Phase 6 — Application configuration | **Pending** |
| Phase 7 — Cutover & rollback | **Pending** |

**Files modified in this session:** `docs/NEON_TO_AIVEN_MIGRATION.md` (new).  
**Files executed:** none. **Database changes:** none. **Credentials exposed:** none.

### Next step required from you
Provide the **Aiven PostgreSQL connection string** through a secure local environment variable (e.g. `AIVEN_DATABASE_URL`), and I will proceed with Phase 3 target validation. Do not paste it into this chat.
