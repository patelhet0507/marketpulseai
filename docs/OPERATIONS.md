# Operations Runbook

Day-2 operations for a deployed MarketPulse AI instance. See
[`DEPLOYMENT.md`](DEPLOYMENT.md) for setup and
[`BACKUP_AND_RECOVERY.md`](BACKUP_AND_RECOVERY.md) for backups and restores.

## 1. Health and readiness

| Endpoint | Purpose | Expected |
|---|---|---|
| `GET /api/health/live` | Process liveness (no DB) | `200 {"status":"live"}` |
| `GET /api/health/ready` | DB connection + schema at this code's Alembic head | `200 {"status":"ready","revision":"c4d7e91a2b63"}` |
| `GET /api/health` | Legacy dashboard health derived from aggregate checks | `200 {"status":"ok"}` or `degraded` |
| `GET /api/health/status` | Full operational snapshot (auth required) | `HEALTHY`, `DEGRADED` or `UNHEALTHY` |
| `GET /api/health/database` | DB connectivity (auth required) | Component state + latency |
| `GET /api/health/migrations` | Current DB revision compared to code head (auth required) | Component state + revisions |
| `GET /api/health/scheduler` | APScheduler process + lease + job state (auth required) | Component state |
| `GET /api/health/providers` | Stored configuration and ingestion outcomes (auth required) | Component state + provider breakdown |
| `GET /api/health/workers` | Heartbeats and leases (auth required) | Component state; Colab is not assumed always-on |
| `GET /api/health/stats` | Row counts (sources, instruments, events, predictions) | `200` |
| `GET /` | App version, auth flags, rate-limit backend | `200` |

Use `/health/live` for container liveness probes and `/health/ready` for
readiness/load-balancer probes. A `503` on `/ready` means DB unreachable or
migrations not applied — **do not auto-create schema**; run Alembic explicitly.

## 2. Logs and correlation

- `LOG_FORMAT=text` for local; `LOG_FORMAT=json` emits one JSON object per line
  for production log collectors. Both formats carry UTC timestamp, severity,
  component, request/job/provider context, duration and status when available.
- The root logging filter sanitizes message text and structured `extra` fields,
  including common credentials, cookies, emails, phone numbers and SSNs. Keep
  exception messages generic; arbitrary personal content cannot be reliably
  classified, so do not pass raw customer/provider payloads to logs.
- Never set `LOG_LEVEL=DEBUG` in production: external provider responses may
  contain untrusted text. `WARNING` is the production default.
- Every HTTP response includes `X-Correlation-ID`. The same ID is written into
  `audit_logs.correlation_id` via a ContextVar, including existing audit calls.
- Audit rows are sanitised (passwords, tokens, keys, cookies redacted). Never
  paste raw `Set-Cookie`, `Authorization` or `X-API-Key` headers into tickets.
- Provider secrets come from env vars; the `sources` table stores only
  `secret_ref` names.

## 3. Rate limiting & abuse

Inspect response headers:

```
X-RateLimit-Limit / Remaining / Reset
X-RateLimit-Backend: redis | in-memory | in-memory-fallback
Retry-After (on 429)
```

- `redis`: shared across instances; `in-memory-fallback` means `REDIS_URL` was
  configured but unreachable — check Redis health immediately.
- `in-memory`: no Redis configured; per-process only (single instance).
- Auth (10/min), recovery (5/hour), research (20/min) are stricter than the
  dashboard default (240/min).
- If behind a proxy, set `TRUST_PROXY_HEADERS=true` **only** when the proxy
  overwrites `X-Forwarded-For`; otherwise clients can spoof rate-limit keys.

## 4. Scheduled work

APScheduler jobs (all intervals UTC, `max_instances=1`, coalescing enabled,
300-second misfire grace): `collect_news` (default 30m), `evaluate_outcomes`
(default 60m), `refresh_prices` (default 24h), `retry_due_jobs` (1m),
`expire_worker_leases` (2m), `evaluate_alerts` (5m), and `scheduler_heartbeat`
(1m). The three core intervals are configurable with
`INGESTION_INTERVAL_MINUTES`, `EVALUATION_INTERVAL_MINUTES`, and
`PRICE_REFRESH_INTERVAL_MINUTES`.

- Run **exactly one** scheduler: either one web process with
  `SCHEDULER_ENABLED=true`, or `python -m app.workers.run_scheduler` once with
  `SCHEDULER_ENABLED=false` on web replicas.
- Free-tier PaaS sleep pauses scheduled jobs; expect gaps after idle periods.
- To trigger manually (authenticated):
  ```bash
  curl -X POST https://api.your-domain.example/api/ingestion/run -H "X-API-Key: ..." \
    -H 'Content-Type: application/json' -d '{"max_documents_per_source":10}'
  curl -X POST https://api.your-domain.example/api/predictions/maturity/run -H "X-API-Key: ..."
  curl -X POST https://api.your-domain.example/api/predictions/evaluate-pending -H "X-API-Key: ..."
  ```

### Retries, leases and alerts

- Transient scheduled failures use bounded exponential backoff:
  `JOB_RETRY_BASE_SECONDS`, `JOB_RETRY_MAX_SECONDS`, and `JOB_TIMEOUT_SECONDS`.
  Validation/configuration failures are terminal. Due retries atomically claim
  and reuse their `job_executions` row, preserving retry count and idempotency.
- Stale `running` job rows are recorded as timed out after
  `JOB_STALE_AFTER_SECONDS`; they are not blindly replayed because arbitrary
  handler side effects may not be safe to repeat.
- `SCHEDULER_LEASE_SECONDS` controls the database singleton lease. Each task
  revalidates the lease before running; a lease holder is elected even during
  simultaneous cold starts. SQLite is suitable for local development only,
  not as a multi-process scheduler lock.
- Expired Colab job leases are requeued up to `COLAB_MAX_ATTEMPTS`, then marked
  failed. Worker availability is based only on heartbeats in the last ten
  minutes. Colab remains pull-based and may be offline at any time.
- In-app alert thresholds are `ALERT_REPEATED_FAILURES`, `ALERT_RATE_LIMITS`,
  `ALERT_FAILED_JOBS`, `ALERT_EXPIRED_LEASES`, and `ALERT_STALE_DATA_HOURS`.
  Webhook delivery is off by default; enabling it requires both
  `ALERT_WEBHOOK_ENABLED=true` and `ALERT_WEBHOOK_URL`. Delivery has not been
  verified unless deployment operators test it separately.
- `/api/health/status` and the Operations page use stored database state; they
  do not call providers. For active alert records, the alert evaluation job
  must be running or an operator must call `POST /api/alerts/refresh`.

## 5. Scaling and connections

- Default `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=10`, `DB_POOL_TIMEOUT=30`,
  `DB_CONNECT_TIMEOUT=10`, `DB_POOL_RECYCLE=1800`.
- For `N` backend replicas, ensure managed PostgreSQL `max_connections` >=
  `N * (pool_size + max_overflow)` plus migration/admin connections. Use a
  connection pooler (PgBouncer / Neon pooler) if needed.
- `pool_pre_ping=True` recycles stale connections after DB idle suspension.
- `uvicorn --workers 1` is the container default; scale horizontally with
  replicas rather than multiple in-process workers sharing APScheduler.

## 6. Secret rotation

| Secret | Rotation effect |
|---|---|
| `AUTH_SECRET_KEY` | **Invalidates all access/refresh tokens** — schedule during maintenance |
| `TOKEN_HASH_PEPPER` | **Invalidates all hashed API/worker tokens** — rotate tokens first |
| `API_KEY` / `EXPERIMENT_TOKEN` | Rotate in secret store, then re-issue client/notebook values |
| Provider keys / FCM service account | Replace in secret store; restart backend |
| `SEC_USER_AGENT` | Update with real contact when ownership/contact changes |

Rotate any credential pasted into a notebook, chat or shell history immediately.

## 7. Migrations in production

1. Take a verified backup first (see `BACKUP_AND_RECOVERY.md`).
2. `alembic current` → confirm expected revision.
3. `alembic upgrade head` (run once, from one instance, before new code serves
   traffic).
4. `alembic current` and `/api/health/ready` → confirm head revision.
5. Never delete/truncate tables manually; migrations are additive and backfill
   ownership onto the bootstrap OWNER.

Global Market Coverage revisions (additive only, no data rewritten):

- `8a1f2c4d6e90` adds `market_calendars.is_early_close` and
  `market_calendars.calendar_source` (existing rows default to
  `is_early_close=false`, `calendar_source='unknown'` - never presented as
  official).
- `b73e19a4c620` creates `price_provider_runs` for auditable provider
  attempts.
- `d5a91c3f82e6` adds `event_clusters`, `event_entity_mentions` and nullable
  `news_events.cluster_id`/`cluster_relation` for story clustering (existing
  events stay unclustered; see `EVENT_INTELLIGENCE.md`).
- `e7b3c9a45d18` adds the Telegram bot tables (`telegram_links`,
  `telegram_link_codes`, `telegram_preferences`, `telegram_deliveries`).
  Downgrade drops only those four tables.

After upgrading, `/api/health/ready` reports revision `e7b3c9a45d18`. Downgrade
with `alembic downgrade d5a91c3f82e6` to drop only the Telegram tables, or
`alembic downgrade b73e19a4c620` to drop the event-intelligence
tables/columns, or `alembic downgrade 8a1f2c4d6e90` to drop `price_provider_runs`, or
`alembic downgrade c4d7e91a2b63` to also drop the two calendar columns. As
always, test downgrades on a restored backup first.

Rollback of the latest revision: `alembic downgrade 014772aaaeb8` (drops
`saved_research`, `api_tokens.kind`, `ml_jobs` ownership/token columns). Test on
a restored staging copy before considering a live downgrade.

## 8. Incident checklist

| Symptom | First checks |
|---|---|
| `503` on `/ready` | DB credentials/TLS, DB sleeping, pending migration |
| `401` for all users after deploy | `AUTH_SECRET_KEY` changed or unset; issue fresh sessions |
| `429` spikes | Check `X-RateLimit-Backend`, proxy `X-Forwarded-For`, auth tier abuse |
| CORS failures | Exact `CORS_ORIGINS`, `TRUSTED_HOSTS`, HTTPS scheme |
| Cookie login fails | `AUTH_COOKIE_SECURE`, `AUTH_COOKIE_DOMAIN`, `SameSite`, proxy `Set-Cookie` stripping |
| CSRF 403 on writes | `mp_csrf` cookie present, `X-CSRF-Token` header, `Origin` allowlist |
| No scheduled ingestion | Scheduler disabled or sleeping host; duplicate schedulers |
| Colab job never claimed | Worker token expired/revoked, wrong `ml:read`/`ml:write` scope, lease expired |

Restore path: follow `BACKUP_AND_RECOVERY.md`; do not reset or recreate the DB.
