# MarketPulseAI — Database Usage Measurement Audit

**Status:** Read-only audit. No application code, database schema, migrations, or data were modified or created.  
**Scope:** How to measure actual PostgreSQL workload *before* any migration. Metrics are split by source: **Neon platform**, **PostgreSQL (direct SQL)**, and **application instrumentation (absent by default)**.

**Warning:** Do not paste connection strings, database credentials, API keys, or user data into this document, chat, or any repository file.

## 1. SQLAlchemy query logging / instrumentation already enabled?

**No.** Instrumentation is present but disabled by default.

| Setting | File | Default | Meaning |
|---|---|---|---|
| `echo_sql: bool = False` | `backend/app/core/config.py` | `False` | Passed to SQLAlchemy `create_engine(echo=...)`. When `False`, no SQL statement logging to stdout/app logs. |
| Connection timeouts applied on connect | `backend/app/db/session.py` | `statement_timeout` / `idle_in_transaction_session_timeout` (best-effort `SET`) | Runtime safety, not query counting. |
| Query event listeners | `backend/app/db/session.py` | None | Only `pool_pre_ping`, `pool_size`, `max_overflow`, `connect_args`. No `before_cursor_execute`/`after_cursor_execute` listeners for statement counting or timing. |
| pg_stat_statements extension | `backend/alembic/versions/*`, `backend/app/db/session.py` | Not referenced | Not installed or enabled by migrations/code. |
| APM/observability deps | `backend/requirements.txt` | psycopg only | No `prometheus_client`, `opentelemetry`, `sentry-sdk`, `structlog` SQL integration found. |

**Conclusion:** The application does **not** count or log individual SQL statements by default. Monthly statement counts, transaction counts, and slow-query attribution require either enabling application instrumentation (code change — out of scope for this audit) or using database-level / platform-level sources described below.

## 2. How to obtain actual monthly SQL statement counts

**Not available from the application.** No statement counter exists.

### Option A — PostgreSQL `pg_stat_statements` (direct DB, if installed)
`pg_stat_statements` tracks cumulative planning/execution statistics per normalized query across all databases. It is **not** installed/enabled in this repo's migrations, so you must check whether your hosting provider exposes it (Neon supports the extension on some plans/tiers, but enabling it may require superuser or provider support).

Read-only check whether it is available:
```sql
SELECT * FROM pg_extension WHERE extname = 'pg_stat_statements';
```
If present, statement counts come from `pg_stat_statements` (calls, total_exec_time, rows, etc.). Reset baseline with `pg_stat_statements_reset()` (superuser) at month start to isolate a month.

### Option B — Neon sql-metrics integration (Neon platform)
Neon exports `neon_pg_stats_userdb` and other sql-metrics through observability integrations (Datadog, Grafana Cloud, OpenTelemetry). This requires an active integration and a non-suspended compute. It does **not** provide a simple "statements per month" counter directly; you aggregate exported Postgres stats over time. Free-tier access to this integration varies by plan.

### Option C — Application middleware (requires code change)
Add a FastAPI middleware or SQLAlchemy event listener to increment an in-process counter per statement/commit. Not present; implementing it is outside this audit's scope.

## 3. How to obtain transaction counts

**Not exposed by the application.**

Direct PostgreSQL (read-only):
```sql
-- Cumulative transactions since last stats reset (database-level)
SELECT datname, xact_commit, xact_rollback, tup_inserted, tup_updated, tup_deleted
FROM pg_stat_database
WHERE datname = current_database();
```
Requires access to `pg_stat_database` (typically available to the connected database user; superuser not strictly required for your own DB).

Neon's exported `neon_pg_stats_userdb` metric only documents `db_size`, `deadlocks`, `inserted`, `updated`, `deleted` — **not** `xact_commit/xact_rollback` — so transaction counts via Neon's export are not guaranteed without checking the actual export shape.

Monthly transaction count = sample difference between two snapshots one month apart (cumulative counters reset on stats reset / restart).

## 4. How to measure database size, table sizes, and index sizes (PostgreSQL)

All read-only, no secrets returned. Execute via a SQL client or Neon SQL Editor.

### Whole database size
```sql
SELECT pg_size_pretty(pg_database_size(current_database())) AS database_size;
SELECT pg_database_size(current_database()) AS database_size_bytes;
```

### Per-table size (including indexes and TOAST)
```sql
SELECT
  schemaname,
  relname AS table_name,
  pg_size_pretty(pg_total_relation_size(relid)) AS total_size,
  pg_size_pretty(pg_relation_size(relid)) AS table_size,
  pg_size_pretty(pg_total_relation_size(relid) - pg_relation_size(relid)) AS indexes_and_toast_size
FROM pg_catalog.pg_statio_user_tables
ORDER BY pg_total_relation_size(relid) DESC
LIMIT 25;
```

### Per-index size
```sql
SELECT
  schemaname,
  relname AS table_name,
  indexrelname AS index_name,
  pg_size_pretty(pg_relation_size(indexrelid)) AS index_size
FROM pg_catalog.pg_statio_user_indexes
ORDER BY pg_relation_size(indexrelid) DESC
LIMIT 25;
```

### Schema growth snapshot (for comparing over days)
```sql
SELECT
  schemaname,
  relname,
  n_tup_ins, n_tup_upd, n_tup_del, n_tup_hot_upd,
  n_live_tup, n_dead_tup,
  last_vacuum, last_autovacuum, last_analyze, last_autoanalyze
FROM pg_catalog.pg_stat_user_tables
ORDER BY n_live_tup DESC
LIMIT 25;
```

### Column / type sizes (if auditing wide tables)
```sql
SELECT
  table_schema, table_name, column_name, data_type,
  character_maximum_length, numeric_precision, numeric_scale
FROM information_schema.columns
WHERE table_schema = 'public'
ORDER BY table_schema, table_name, ordinal_position;
```

**Note:** Do not `SELECT *` from large user tables (e.g. `raw_documents`, `news_events`, `price_bars`) during sizing; use `pg_*` size functions instead to avoid pulling row data.

## 5. How to measure peak and average active connections

**Current connections only from PostgreSQL (point-in-time):**
```sql
SELECT state, count(*) AS connection_count
FROM pg_stat_activity
WHERE datname = current_database()
GROUP BY state
ORDER BY connection_count DESC;
```
States include `active`, `idle`, `idle in transaction`, `idle in transaction (aborted)`, `fastpath function call`, `disabled`.

**Peak/average over time:** PostgreSQL does not store historical connection peaks without an external sampler. You must sample `pg_stat_activity` repeatedly (e.g. every minute via a cron job / sidecar) and record max (`peak`) and mean (`average`) of `active` + `idle` connections.

**Neon platform:** `neon_connection_counts` metric (via sql-metrics integration) reports total connections by state (`active`, `idle`, ...), derived from `pg_stat_activity`. This requires an active observability integration; not a built-in counter you can query via plain SQL historically.

**App context:** `backend/app/db/session.py` uses `pool_size=3`, `max_overflow=2` → max 5 concurrent Postgres connections per backend process. One uvicorn worker + optional scheduler process ≈ 10 connections max. Neon PgBouncer/pooled endpoints may multiplex these.

## 6. How to measure daily database growth

**No automated daily growth tracking exists in the app.** Measure by sampling database/table sizes daily.

Manual daily sampling (read-only):
```sql
-- Run once per day, record result + timestamp externally
SELECT
  pg_database_size(current_database()) AS db_size_bytes,
  (SELECT pg_total_relation_size(relid)
   FROM pg_catalog.pg_statio_user_tables
   ORDER BY pg_total_relation_size(relid) DESC LIMIT 1) AS largest_table_bytes;
```

Store each day's row in an external sheet or a scratch table you create outside the app schema (do not modify app tables). Growth = difference between consecutive samples.

**Neon platform:** `neon_db_total_size` (via integration) or consumption API `root_branch_bytes_month` / `child_branch_bytes_month` (Launch+/paid; see section 8) give storage trend, but the Free plan may not expose the consumption API (returns 403).

## 7. How to inspect slow queries and identify high-frequency query paths

### Without pg_stat_statements (current repo state)
- **Current only (point-in-time):** `pg_stat_activity` shows the currently executing query (`query`, `state`, `query_start`, `pid`, `application_name`). Useful for catching a slow query *while it is running*:
  ```sql
  SELECT pid, state, query_start, now() - query_start AS query_duration,
         application_name, query
  FROM pg_stat_activity
  WHERE datname = current_database() AND state != 'idle'
  ORDER BY query_start;
  ```
- **Neon Console:** Neon has a "Monitor query performance" / active-queries page in the Console. Neon default logging has `log_statement = none`, `log_min_duration_statement = -1` (slow-query logging off). You can enable slow-query logging on a compute via Neon API (`pg_settings.log_min_duration_statement`, min 500ms) — see Neon docs — but statement text then goes to logs and may include literals.

### With pg_stat_statements (if installed/enabled)
```sql
SELECT query, calls, total_exec_time, mean_exec_time, rows, max_exec_time
FROM pg_stat_statements
WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
ORDER BY total_exec_time DESC
LIMIT 20;
```
Identifies high-frequency (`calls`) and slow (`mean_exec_time`, `max_exec_time`) normalized query paths.

**Application instrumentation for high-frequency paths:** Absent. No middleware counts route→SQL mappings. High-frequency query paths must be inferred by correlating API routes (`backend/app/api/routes/*`) with likely table access, or by adding tracing (code change).

## 8. How to retrieve Neon compute usage and quota exhaustion details (Neon dashboard)

**Source:** Neon Console (platform-level; no SQL).

### Console locations (Neon docs)
- **Monitoring dashboard:** Console project/branch menu → Compute dropdown → usage/performance charts.
- **Monitor billing and usage:** usage summary page.
- **Postgres logs:** Console Logs page shows a fixed set of Postgres errors/warnings with names redacted (no integration needed).
- **Active queries / query performance:** Console pages for live and slow-query monitoring.

### Neon Consumption API (usage-based plans; Free returns 403)
Endpoints (`https://console.neon.tech/api/v2/...`), authenticated with Neon API key, require `org_id`:
- `GET /consumption_history/v2/projects` — project totals: compute, storage, data transfer, extra branches, Functions, AI Gateway, Object Storage. Granularity hourly (last 168h), daily (last 60 days), monthly (last year).
- `GET /consumption_history/v2/branches` — per-branch attribution of compute/storage/Functions.

Key metrics for this app: `compute_unit_seconds` (→ CU-hours), `root_branch_bytes_month`, `child_branch_bytes_month`, `public_network_transfer_bytes`.

**Important:** Organizations on the **Free plan return `403 Forbidden`** from these endpoints. Data is updated ~every 15 minutes; polling does not wake suspended computes. Legacy consumption APIs exist for older plans.

### Free plan quota (per Neon docs as inspected)
- 100 CU-hours/project/month (Free plan). Each CU ≈ 4 GB RAM + associated CPU.
- Storage priced per GB-month; public network transfer allowance applies.
- Exact current free-tier limits should be confirmed in Neon Console/Pricing because plan terms change.

### Quota exhaustion signs
- Compute suspends (Scale to Zero) when idle; webhooks/scheduler are affected during suspension.
- `403` on consumption API (Free plan).
- Storage approaching free GB-month cap.

## 9. Neon usage metrics unavailable without a paid plan or additional instrumentation

| Metric category | Neon Free plan | Paid / integration | Notes |
|---|---:|---:|---|
| Consumption API (`compute_unit_seconds`, storage, transfer) | ❌ 403 | Launch/Scale/Agent/Enterprise | Monthly SQL statement counts not part of this API anyway. |
| `neon_db_total_size`, `neon_connection_counts` export | Integration-dependent | Datadog/Grafana/OTLP | Requires active observability integration; compute must be active (not suspended). |
| `neon_pg_stats_userdb` row-level insert/update/delete | Integration-dependent | — | Documented fields only: `db_size`, `deadlocks`, `inserted`, `updated`, `deleted`; transactions not guaranteed. |
| Historical peak/average connections | ❌ | Integration + sampling | PostgreSQL does not store history; Neon export helps only while integration active. |
| Slow-query history / `pg_stat_statements` | ❌ (not installed) | Extension + superuser/provider | Not present in app migrations. |
| Per-branch compute/storage attribution | ❌ Free | Branch metrics API (Launch+) | Useful only if you create multiple Neon branches. |
| Query text / parameter logging | ❌ Off by default | `log_min_duration_statement` via API (min 500ms) | Statement text may include literals; enable only temporarily. |
| Real-time application route → SQL mapping | ❌ | App instrumentation (code change) | None exists. |

## 10. Safe, read-only SQL query collection

Execute these against the existing database via a SQL client or Neon SQL Editor. **All are SELECT-only; none create, drop, alter, insert, update, delete, or expose connection strings/credentials/user row data.** Replace `current_database()` only if you need a specific database name; otherwise keep as-is.

**A. Database size**
```sql
SELECT pg_size_pretty(pg_database_size(current_database())) AS database_size;
```

**B. Largest user tables by total size (incl. indexes/TOAST)**
```sql
SELECT
  schemaname, relname AS table_name,
  pg_size_pretty(pg_total_relation_size(relid)) AS total_size,
  pg_size_pretty(pg_relation_size(relid)) AS table_size,
  pg_size_pretty(pg_total_relation_size(relid) - pg_relation_size(relid)) AS non_table_size
FROM pg_catalog.pg_statio_user_tables
ORDER BY pg_total_relation_size(relid) DESC
LIMIT 20;
```

**C. Largest indexes**
```sql
SELECT
  schemaname, relname AS table_name, indexrelname AS index_name,
  pg_size_pretty(pg_relation_size(indexrelid)) AS index_size
FROM pg_catalog.pg_statio_user_indexes
ORDER BY pg_relation_size(indexrelid) DESC
LIMIT 20;
```

**D. Current connections by state**
```sql
SELECT state, count(*) AS connection_count
FROM pg_stat_activity
WHERE datname = current_database()
GROUP BY state
ORDER BY connection_count DESC;
```

**E. Currently running (non-idle) queries**
```sql
SELECT pid, state, query_start,
       now() - query_start AS duration,
       application_name, left(query, 200) AS query_prefix
FROM pg_stat_activity
WHERE datname = current_database() AND state <> 'idle'
ORDER BY query_start;
```

**F. Table row counts and bloat hints (live/dead rows)**
```sql
SELECT
  schemaname, relname AS table_name,
  n_live_tup AS live_rows, n_dead_tup AS dead_rows,
  last_vacuum, last_autovacuum, last_analyze, last_autoanalyze
FROM pg_catalog.pg_stat_user_tables
ORDER BY n_live_tup DESC
LIMIT 20;
```

**G. Cumulative transaction and tuple stats (snapshot for month-over-month diff)**
```sql
SELECT datname, xact_commit, xact_rollback,
       tup_inserted, tup_updated, tup_deleted,
       stats_reset
FROM pg_stat_database
WHERE datname = current_database();
```

**H. Check pg_stat_statements availability (read-only; may return zero rows if not installed)**
```sql
SELECT extname, extversion FROM pg_extension WHERE extname = 'pg_stat_statements';
```

**I. Database and role info (metadata only)**
```sql
SELECT datname FROM pg_database WHERE datistemplate = false;
SELECT rolname, rolcanlogin FROM pg_roles;
```

### Queries to AVOID (not part of this safe set)
- `SELECT *` / `SELECT ... FROM <large app table>` on `raw_documents`, `news_events`, `price_bars`, `notifications`, `audit_logs` — pulls user data and can be heavy.
- Anything with `INSERT/UPDATE/DELETE/CREATE/DROP/ALTER/TRUNCATE`.
- `pg_stat_statements_reset()` — mutates stats baseline (superuser).
- `EXPLAIN ANALYZE` on write-heavy tables during peak — adds load; use off-peak and read-only `EXPLAIN` if needed.

### Suggested measurement cadence (manual, external record)
| Cadence | What to record | Where |
|---|---|---|
| Daily | `pg_database_size`, largest table sizes | External sheet / scratch non-app table |
| Weekly | Connections peak/average samples from `pg_stat_activity` | External sheet |
| Monthly | `pg_stat_database` snapshot diff (transactions, tuples) | External sheet |
| On-demand | `pg_stat_activity` slow/running queries; Neon Console usage page | Neon Console + SQL |

**Responsibility split:**
- **Application code:** no built-in counters (would require code change).
- **PostgreSQL (direct SQL):** sizes, current connections, current queries, cumulative table/transaction stats (snapshots only).
- **Neon platform:** Console monitoring, compute/storage/transfer consumption (Launch+ API; Free returns 403), scale-to-zero behavior, logs.
