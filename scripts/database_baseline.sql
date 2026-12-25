-- ============================================================================
-- MarketPulseAI — Safe Database Baseline Measurement Script
--
-- Purpose: Capture a read-only baseline of PostgreSQL workload, size, and
--          activity BEFORE any migration. Safe to run against an existing
--          Neon (or other PostgreSQL) database.
--
-- SCOPE & SAFETY:
--   - Every statement here is SELECT-only.
--   - Nothing creates, drops, alters, inserts, updates, deletes, or truncates.
--   - Nothing exposes connection strings, credentials, or private user row data.
--   - Nothing enables SQL logging, installs extensions, or changes Neon config.
--   - Nothing modifies application code or database schema/data.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- Section A: Database size
-- Measures: total size of the current database (all objects).
-- ----------------------------------------------------------------------------
SELECT pg_size_pretty(pg_database_size(current_database())) AS database_size;

SELECT pg_database_size(current_database()) AS database_size_bytes;

-- ----------------------------------------------------------------------------
-- Section B: Largest user tables by total size (table + indexes + TOAST)
-- Measures: which tables dominate storage; baseline for growth comparison.
-- ----------------------------------------------------------------------------
SELECT
  schemaname,
  relname AS table_name,
  pg_size_pretty(pg_total_relation_size(relid)) AS total_size,
  pg_size_pretty(pg_relation_size(relid)) AS table_size,
  pg_size_pretty(pg_total_relation_size(relid) - pg_relation_size(relid)) AS indexes_and_toast_size
FROM pg_catalog.pg_statio_user_tables
ORDER BY pg_total_relation_size(relid) DESC
LIMIT 25;

-- ----------------------------------------------------------------------------
-- Section C: Largest indexes by size
-- Measures: which indexes consume the most storage; useful for growth checks.
-- ----------------------------------------------------------------------------
SELECT
  schemaname,
  relname AS table_name,
  indexrelname AS index_name,
  pg_size_pretty(pg_relation_size(indexrelid)) AS index_size
FROM pg_catalog.pg_statio_user_indexes
ORDER BY pg_relation_size(indexrelid) DESC
LIMIT 25;

-- ----------------------------------------------------------------------------
-- Section D: Table row estimates and bloat hints (live/dead rows)
-- Measures: approximate row counts per table, dead-row accumulation, and
--           vacuum/analyze recency. n_live_tup / n_dead_tup are estimates
--           maintained by PostgreSQL's statistics collector (not exact counts).
-- ----------------------------------------------------------------------------
SELECT
  schemaname,
  relname AS table_name,
  n_live_tup AS live_row_estimate,
  n_dead_tup AS dead_row_estimate,
  last_vacuum,
  last_autovacuum,
  last_analyze,
  last_autoanalyze
FROM pg_catalog.pg_stat_user_tables
ORDER BY n_live_tup DESC
LIMIT 25;

-- ----------------------------------------------------------------------------
-- Section E: Cache (buffer) statistics for user tables
-- Measures: heap and index cache hit ratios to infer read workload pressure.
--           heap_blks_hit / (heap_blks_hit + heap_blks_read) = table cache hit ratio.
--           idx_blks_hit   / (idx_blks_hit   + idx_blks_read)   = index cache hit ratio.
--           Counters are cumulative since last statistics reset.
-- ----------------------------------------------------------------------------
SELECT
  schemaname,
  relname AS table_name,
  heap_blks_read AS heap_blocks_read,
  heap_blks_hit  AS heap_blocks_hit,
  CASE WHEN heap_blks_read + heap_blks_hit = 0 THEN NULL
       ELSE round(100.0 * heap_blks_hit / NULLIF(heap_blks_read + heap_blks_hit, 0), 2)
  END AS heap_cache_hit_ratio_percent,
  idx_blks_read AS index_blocks_read,
  idx_blks_hit  AS index_blocks_hit,
  CASE WHEN idx_blks_read + idx_blks_hit = 0 THEN NULL
       ELSE round(100.0 * idx_blks_hit / NULLIF(idx_blks_read + idx_blks_hit, 0), 2)
  END AS index_cache_hit_ratio_percent
FROM pg_catalog.pg_statio_user_tables
ORDER BY (heap_blks_read + heap_blks_hit + idx_blks_read + idx_blks_hit) DESC
LIMIT 25;

-- ----------------------------------------------------------------------------
-- Section F: Connection activity (point-in-time snapshot)
-- Measures: current connections by state for the current database.
--           States: active, idle, idle in transaction, etc.
--           Repeat this query over time to estimate peak/average connections.
-- ----------------------------------------------------------------------------
SELECT state, count(*) AS connection_count
FROM pg_stat_activity
WHERE datname = current_database()
GROUP BY state
ORDER BY connection_count DESC;

-- ----------------------------------------------------------------------------
-- Section G: Currently running (non-idle) queries
-- Measures: queries executing right now, their duration, and application name.
--           Useful to catch slow/long-running queries at the moment of capture.
-- ----------------------------------------------------------------------------
SELECT
  pid,
  state,
  query_start,
  now() - query_start AS query_duration,
  application_name,
  left(query, 200) AS query_prefix
FROM pg_stat_activity
WHERE datname = current_database() AND state <> 'idle'
ORDER BY query_start;

-- ----------------------------------------------------------------------------
-- Section H: Cumulative transaction and tuple statistics
-- Measures: lifetime commits, rollbacks, inserts, updates, deletes since the
--           last statistics reset. Capture before/after snapshots to derive
--           per-interval rates (delta between snapshots).
--           stats_reset shows when these counters were last reset.
-- ----------------------------------------------------------------------------
SELECT
  datname,
  xact_commit,
  xact_rollback,
  tup_inserted,
  tup_updated,
  tup_deleted,
  stats_reset
FROM pg_stat_database
WHERE datname = current_database();

-- ----------------------------------------------------------------------------
-- Section I: Check pg_stat_statements availability (read-only probe)
-- Measures: whether the pg_stat_statements extension is installed.
--           If present, it can be used later for per-query call/execution stats.
--           Returns zero rows when not installed.
-- ----------------------------------------------------------------------------
SELECT extname, extversion
FROM pg_extension
WHERE extname = 'pg_stat_statements';

-- ----------------------------------------------------------------------------
-- Section J: Database and role metadata (metadata only, no user data)
-- Measures: list of non-template databases and login-capable roles.
-- ----------------------------------------------------------------------------
SELECT datname
FROM pg_database
WHERE datistemplate = false
ORDER BY datname;

SELECT rolname, rolcanlogin
FROM pg_roles
ORDER BY rolname;

-- ============================================================================
-- END OF SCRIPT — All statements are SELECT-only.
-- ============================================================================
