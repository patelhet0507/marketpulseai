# MarketPulseAI — Database Baseline Runbook

**Purpose:** Capture a safe, read-only baseline of PostgreSQL workload, size,
and activity before any migration. Repeat at 24 hours and 7 days to estimate
growth and workload.

**Scope:** Measurement only. No application code, database schema, migrations,
or data are changed.

**Safety rules (do not violate):**
- Do NOT enable SQL logging (`echo_sql`, `log_statement`, `log_min_duration_statement`).
- Do NOT install PostgreSQL extensions (e.g. `pg_stat_statements`).
- Do NOT change Neon configuration (compute settings, pg_settings, autovacuum).
- Do NOT modify application code.
- Do NOT run destructive operations or migrations (`INSERT/UPDATE/DELETE/CREATE/DROP/ALTER/TRUNCATE`).
- Do NOT connect to a new provider or initiate a migration.
- Do NOT paste connection strings, credentials, API keys, or user row data into this document, chat, or any repository file.

---

## Prerequisites

1. A running Neon project/branch for MarketPulseAI with the application schema already migrated (`alembic upgrade head` applied).
2. A SQL client that can connect to Neon over SSL (psql, pgAdmin, DBeaver, or the Neon SQL Editor in the Console).
3. The database connection string (DATABASE_URL) — keep it in your password manager / Neon Console only; never commit it.
4. A place to record snapshots externally (spreadsheet, text file, or notes app). Do not store snapshots inside the app's database tables.

---

## Files used

| File | Purpose |
|---|---|
| `scripts/database_baseline.sql` | All read-only baseline queries (SELECT-only). |
| `docs/DATABASE_BASELINE_RUNBOOK.md` | This document — exact run instructions. |

---

## Step-by-step: run the baseline against Neon

### Step 1 — Open a SQL connection to Neon

From the Neon Console, copy the connection string for your target branch (read-write endpoint, e.g. `.../dbname?sslmode=require`). Connect with your SQL client using the database user/password from Neon. Do not write the connection string into any file in this repository.

### Step 2 — Run the baseline script

Execute every statement in `scripts/database_baseline.sql` against the current database, in order. Record the full output of each query (table results and any messages) together with:

- Date/time of capture (UTC).
- Which database/branch/endpoint was targeted.
- Whether the Neon compute was active or just woke from Scale to Zero.

Suggested snapshot record format (external file only):

```
BASELINE SNAPSHOT
Captured at (UTC): 2026-12-25T10:00:00Z
Database/branch: <target branch, no credentials>
Compute state: active | suspended-then-woken

[Query A — database size]
<paste result>

[Query B — largest tables]
<paste result>

... etc for every query section ...

END SNAPSHOT
```

### Step 3 — Save the snapshot

Save the external snapshot file with a name like `baseline-2026-12-25T10-00-00Z.txt`. Do not include credentials or user row data.

---

## What to capture again and when

| Snapshot | When | Purpose |
|---|---|---|
| **Baseline (T0)** | Now | Starting point for size, row counts, transaction/tuple counters, connection counts. |
| **24-hour (T1)** | ~24 hours after baseline | Short-term growth and workload rate; catches daily ingestion/dispatch cycles if they run within 24h. |
| **7-day (T2)** | ~7 days after baseline | Weekly growth trend; captures recurring scheduler/ingestion jobs (ingest every 30 min, evaluation 60 min, dispatch intervals) across a full week. |

**For each repeat snapshot:** run the same `scripts/database_baseline.sql` against the same database/branch and record output with a new timestamp. Keep the compute active during capture (run a trivial query like `SELECT 1` first if the compute was suspended).

---

## How to compare snapshots (growth & workload estimation)

All counters in the baseline script are **cumulative** since the last PostgreSQL statistics reset. To estimate per-interval rates, subtract the earlier snapshot value from the later snapshot value for the same counter.

### What to compare

| Metric | Source query | How to derive rate |
|---|---|---|
| Database total size | Section A (pg_database_size) | (T1 − T0) bytes over interval; annualize for storage projection. |
| Largest table sizes | Section B (pg_total_relation_size) | Identify fastest-growing tables; delta per interval. |
| Largest indexes | Section C | Index storage growth over interval. |
| Live/dead row estimates | Section D | Row growth per table; dead-row accumulation between vacuums. |
| Cache hit ratios | Section E | Read pressure: hit ratio = hits / (hits + reads). |
| Connections by state | Section F | Point-in-time concurrency; sample repeatedly to estimate peak/average. |
| Running queries | Section G | Currently slow/long queries at capture time. |
| Transactions + tuples | Section H | (commits T1 − T0) / interval = transactions per unit time; same for rollbacks, inserts, updates, deletes. |
| pg_stat_statements present? | Section I | If installed, later per-query stats possible; otherwise not available. |

### Example comparison (illustrative only — replace with your real numbers)

```
Database size:
  T0: 84 MB
  T1 (24h): 85 MB  -> ~1 MB/day growth at current ingestion scope
  T2 (7d): 92 MB   -> ~8 MB/week

Transactions (xact_commit):
  T0: 12,340
  T1 (24h): 14,210 -> ~1,870 commits/day (~1.3/min)
```

### How to compare without exposing credentials or private user data

- Store snapshots in an external file/spreadsheet **outside** this repository and outside the application database.
- Redact/omit any values that could identify users (emails, names, Telegram IDs, instrument holdings specific to one user). The baseline script intentionally avoids `SELECT *` from user tables and only returns aggregate sizes/counts, so its output should already contain no private row data — but review each pasted result before saving/sharing.
- Never include `DATABASE_URL`, passwords, API keys, Neon API keys, or tokens in snapshot files.
- If sharing snapshots with anyone, replace database/branch names with generic labels (e.g. "production-branch") and remove timestamps that correlate to specific user actions if desired.

---

## PostgreSQL statistics resets — why before/after snapshots are necessary

PostgreSQL's statistics collector (`pg_stat_database`, `pg_statio_user_tables`, `pg_stat_activity`) maintains **cumulative counters** (commits, rollbacks, rows inserted/updated/deleted, blocks read/hit) starting from the last **statistics reset**.

Key facts:
- Counters are **not** per-day or per-month buckets; they keep increasing until reset.
- `stats_reset` (returned by Section H) shows the timestamp when these cumulative counters were last reset to zero.
- A reset happens automatically after crash recovery, certain maintenance operations, or explicitly via `pg_stat_statements_reset()` / `pg_stat_reset()` (superuser functions). This script does **not** call any reset function.

**Therefore:**
- A single snapshot gives only a lifetime total, not a rate.
- To estimate workload over 24 hours or 7 days, you must take **before and after snapshots** and compute the **delta** between them.
- If `stats_reset` falls between your two snapshots (rare in normal operation), the delta is invalid; note `stats_reset` in every snapshot so you can detect this.

This runbook deliberately does **not** reset statistics (no superuser function calls), because that would alter database state and is outside the measurement scope.

---

## What is measured vs what is unavailable (Neon-specific)

### Available from this script (PostgreSQL direct SQL, read-only)
- Database size (Section A).
- Table and index sizes (Sections B, C).
- Row estimates, dead rows, vacuum recency (Section D).
- Cache hit ratios (Section E).
- Current connections by state (Section F).
- Currently running queries (Section G).
- Cumulative transaction/tuple stats (Section H).
- `pg_stat_statements` availability probe (Section I).
- Database/role metadata (Section J).

### Available from Neon platform (Console / API — NOT from this script)
- Compute/storage/transfer consumption (Neon Consumption API; Free plan returns `403 Forbidden`).
- `neon_db_total_size`, `neon_connection_counts` export (requires active observability integration; compute must not be suspended).
- Slow-query history / `pg_stat_statements` data (extension not installed by app; not part of this script).
- Historical peak/average connections (PostgreSQL does not store history; requires repeated external sampling).
- Query text / parameter logging (off by default; enabling it changes Neon config — outside scope).

### Not available without code change (out of scope)
- Per-route / per-endpoint SQL statement counts.
- Application-level transaction counters.
- Real-time dashboard of route-to-SQL mapping.

---

## Expected output format

Each query section returns a result set similar to:

```
-- Section A
 pg_size_pretty
----------------
 84 MB
(1 row)

 pg_database_size
------------------
 88047616
(1 row)

-- Section B
 schemaname |       table_name       | total_size | table_size | indexes_and_toast_size
------------+------------------------+------------+------------+------------------------
 public     | price_bars             | 12 MB      | 8 MB       | 4 MB
 public     | raw_documents          | 6 MB       | 4 MB       | 2 MB
...
(25 rows)

-- Section F
      state       | connection_count
------------------+------------------
 idle             | 3
 active           | 1
(2 rows)
```

Save each result set verbatim in your external snapshot file, labeled by section and timestamp.

---

## Confirmation

- No application code was modified.
- No database schema, migrations, or data were changed.
- No SQL logging was enabled.
- No PostgreSQL extensions were installed.
- No Neon configuration was changed.
- No destructive operations were run.
- No new provider connection or migration was initiated.
- This runbook only prepares the measurement process; it does not produce production measurements itself.
