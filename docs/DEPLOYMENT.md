# Deployment & Infrastructure Readiness v1

This document describes a **practical, low-cost deployment architecture** for
MarketPulse AI. **No deployment has been performed by this repository.** All
steps below are manual. Free tiers are suitable for evaluation and personal use,
not for guaranteed always-on production service.

## 1. Architecture

```
Browser / PWA  ──HTTPS──>  Static frontend (Vercel / Netlify / Cloudflare Pages / nginx)
                                  │  VITE_API_BASE_URL (build-time)
                                  │  credentials: include (HttpOnly cookies + CSRF)
                                  ▼
                        FastAPI backend (container / PaaS)
                        ├── APScheduler OR 1 dedicated scheduler container
                        ├── Optional Redis (rate limiting, multi-instance)
                        └── Managed PostgreSQL (TLS, backups, migrations via Alembic)

Google Colab notebooks ──HTTPS──> /api/ml/* (scoped hashed worker tokens, pull-based)
```

- **Shared global data:** events, instruments, prices, predictions, outcomes.
- **Per-user data:** accounts, sessions, watchlists, notifications, settings,
  saved research, personal API keys, owned experiments.
- **APScheduler** is in-process by default (`SCHEDULER_ENABLED=false` in the
  container image). Run **either** one web process with
  `SCHEDULER_ENABLED=true`, **or** set it false everywhere and run
  `python -m app.workers.run_scheduler` exactly once. Never run multiple
  schedulers against one database.
- **No automated deployment** from CI. Migrations are an explicit release step.

## 2. Hosting comparison (verify current provider pricing before committing)

### Frontend (static build)

| Option | Free-tier fit | Limitations | After free allowance |
|---|---|---|---|
| Cloudflare Pages | Good | Build minutes and bandwidth caps; no Python runtime | Usage-based, low cost at personal scale |
| Vercel | Good | Hobby limits on bandwidth/builds; commercial-use rules apply | Pro per-seat/usage pricing |
| Netlify | Good | 100 GB/month bandwidth class limits; build minutes capped | Pro usage-based |
| Self-hosted nginx container | Full control | You manage TLS, DNS, backups, uptime | VPS cost (e.g. small cloud VM) |

All require `VITE_API_BASE_URL=https://api.your-domain.example/api` at **build
time** and SPA fallback to `index.html`.

### Backend (FastAPI)

| Option | Free-tier fit | Sleeping / cold start | RAM / CPU / worker limits | Approximate pricing after free |
|---|---|---|---|---|
| Render Free Web Service | Evaluation only | **Sleeps after ~15 min idle**; first request can take tens of seconds | ~512 MB RAM, shared CPU, 750 free hours/month | Starter ~$7+/month (always on) |
| Fly.io | No always-free VM; low-cost personal tier | Machines can be stopped/scaled to zero manually | 256 MB shared-cpu VM can run FastAPI; more RAM needed for ML | Typically ~$2–5+/month for one small VM |
| Railway | Trial credit, then usage-based | No forced sleep while running | Usage-based CPU/RAM; short trial | Typically ~$5+/month upward |
| Self-hosted Docker VPS | Production control | None unless stopped | Sized by host | Small VPS ~$4–10+/month |

**Do not assume free backend hosting is always-on.** Cold starts affect login
tokens, user-triggered ingestion and Colab worker polls. APScheduler intervals
do **not** run while a sleeping service is stopped.

### Managed PostgreSQL

| Option | Free-tier fit | Storage / idle limits | After free allowance |
|---|---|---|---|
| Neon | Good for dev/small personal | ~0.5 GB class storage; compute autosuspends when idle (wake latency) | Usage-based compute/storage |
| Supabase | Good for dev/small personal | ~500 MB DB; projects pause after ~7 days inactivity | Pro monthly + usage |
| Railway / Render Postgres | Trial or paid | Shared compute; backup retention limited on free | ~$5–15+/month |
| Self-hosted PostgreSQL (container/VPS) | Full control | You own backups, TLS and patches | VPS disk + RAM |

Production recommendations: enable TLS (`sslmode=require`), daily automated
backups with point-in-time recovery where available, restrict network access to
the backend only, and test restores before go-live.

### Redis (optional)

| Option | Free-tier fit | Limitations | After free |
|---|---|---|---|
| Upstash Redis | Good | Command/day and storage caps; REST/TLS endpoint | Pay-per-request |
| Self-hosted `redis:7-alpine` | Local/compose | You manage persistence/AOF and patching | RAM on host |

Redis is **optional for local development**: without `REDIS_URL` the rate
limiter explicitly falls back to in-memory (`X-RateLimit-Backend:
in-memory-fallback`). For **multiple backend instances**, Redis is required for
shared rate-limit counters.

### Persistent storage

- PostgreSQL data lives in the managed DB or the `marketpulse_pgdata` volume.
- Local SQLite (`backend/marketpulse.db`) is dev/test only and is gitignored.
- `/app/.data` volume is reserved for local artifacts; model weights are not
  bundled in images. Heavy ML adapters require separate storage/artifact setup.

## 3. Containerisation

Files:

| File | Purpose |
|---|---|
| `backend/Dockerfile` | Multi-stage Python 3.12-slim image, `/opt/venv`, non-root `appuser`, `/api/health/live` healthcheck, single uvicorn worker |
| `backend/.dockerignore` | Excludes `.env`, DB files, caches, tests from image context |
| `frontend/Dockerfile` | Multi-stage `node:20-alpine` build → `nginx:1.27-alpine`, non-root `nginx`, port 8080, healthcheck |
| `frontend/nginx.conf` | Non-root-friendly nginx config, SPA fallback, PWA no-cache rules, security headers |
| `frontend/.dockerignore` | Excludes `node_modules`, `dist`, `.env` |
| `docker-compose.yml` | Local stack: PostgreSQL, optional Redis (`--profile redis`), backend, frontend, optional dedicated scheduler (`--profile scheduler`) |
| `docker-compose.prod.yml` | Production reference overlay: required env validation, no published DB ports, resource limits, `SCHEDULER_ENABLED=false` |

Local validation (no secrets required):

```bash
docker compose config --quiet
docker compose -f docker-compose.yml -f docker-compose.prod.yml config --quiet \
  DATABASE_URL=postgresql+psycopg://u:p@db.example/marketpulse \
  AUTH_SECRET_KEY=... TOKEN_HASH_PEPPER=... \
  CORS_ORIGINS=https://app.example.com TRUSTED_HOSTS=api.example.com,app.example.com \
  SEC_USER_AGENT="MarketPulseAI you@your-domain.example" \
  VITE_API_BASE_URL=https://api.example.com/api
```

Local run:

```bash
cp .env.example .env            # edit local values only
docker compose up -d --build
docker compose exec backend alembic upgrade head
docker compose ps               # all healthy
```

Optional Redis + dedicated scheduler:

```bash
# set REDIS_URL=redis://redis:6379/0 in .env
docker compose --profile redis --profile scheduler up -d --build
```

## 4. Environment validation and safe startup

`backend/app/core/env_validation.py` runs automatically when
`ENVIRONMENT=production` and can be run explicitly:

```bash
cd backend && python -m app.core.env_validation
```

Production fails fast on: missing/short `AUTH_SECRET_KEY`, SQLite or default DB
passwords, wildcard or non-HTTPS `CORS_ORIGINS`, wildcard/missing
`TRUSTED_HOSTS`, insecure cookies, `DEMO_MODE=true`, or placeholder
`SEC_USER_AGENT`. Error messages name variables, never values.

`app/main.py` lifespan verifies required tables (`users`, `sources`,
`alembic_version`) and raises on missing schema in production — it **never**
auto-creates or resets tables. Readiness endpoint `/api/health/ready` reports
`503` until DB and Alembic revision are present.

Database pooling (`app/db/session.py`): `pool_pre_ping`, configurable
`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE`,
`DB_CONNECT_TIMEOUT`, optional `DB_STATEMENT_TIMEOUT_MS`.

## 5. Manual deployment steps (example: static frontend + PaaS backend + Neon)

1. **Create managed PostgreSQL** (TLS, daily backups). Copy the
   `postgresql+psycopg://...?sslmode=require` connection string into the
   backend secret store.
2. **Deploy backend container** (or PaaS Python service) with the variables
   from `.env.production.example`. Use `CMD` from `backend/Dockerfile`; start
   command on PaaS: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`.
3. **Run migrations explicitly before traffic**:
   ```bash
   cd backend
   alembic current            # confirm baseline
   alembic upgrade head       # b3e8f12c9d41
   alembic current            # confirm head
   ```
   Never run `downgrade` on a live production DB without a tested backup.
4. **Validate startup**: `GET /api/health/live` → 200,
   `GET /api/health/ready` → `{"status":"ready", ...}`,
   `GET /api/settings/public` → expected flags.
5. **Create real accounts**: bootstrap OWNER has an unusable password; use an
   OWNER session or legacy key to create named accounts, then retire shared
   bootstrap keys. Self-service registration is enabled by default; set
   `REGISTRATION_ENABLED=false` to disable public sign-up.
6. **Deploy frontend** with `VITE_API_BASE_URL=https://api.your-domain.example/api`
   and SPA fallback to `index.html`. Publish `/sw.js` and
   `manifest.webmanifest` with `Cache-Control: no-cache`.
7. **Configure DNS + HTTPS** (Section 6), then verify login, CSRF, CORS and
   rate-limit headers from the real domain.
8. **Enable scheduled work**: either one web instance with
   `SCHEDULER_ENABLED=true` or the dedicated scheduler container once.
9. **Configure backups and alerts** (see `BACKUP_AND_RECOVERY.md` and
   `OPERATIONS.md`).

## 6. Domain, HTTPS, CORS, cookies and reverse proxy

| Setting | Example | Notes |
|---|---|---|
| Frontend origin | `https://app.your-domain.example` | Static hosting, HSTS enabled |
| API origin | `https://api.your-domain.example` | FastAPI behind TLS proxy |
| `VITE_API_BASE_URL` | `https://api.your-domain.example/api` | Build-time variable |
| `CORS_ORIGINS` | `https://app.your-domain.example` | Exact HTTPS origin, no `*` |
| `TRUSTED_HOSTS` | `api.your-domain.example,app.your-domain.example` | Starlette host check |
| `AUTH_COOKIE_SECURE` | `true` | Default true in production |
| `AUTH_COOKIE_SAMESITE` | `lax` | `strict` if same-site; `none` requires Secure + cross-site handling |
| `AUTH_COOKIE_DOMAIN` | `.your-domain.example` | Only when sharing across subdomains; otherwise leave empty |
| `TRUST_PROXY_HEADERS` | `false` (or `true` behind trusted proxy) | Controls `X-Forwarded-For` trust for rate limiting |

Reverse proxy requirements:

- Terminate TLS (HSTS `max-age=31536000; includeSubDomains`).
- Forward `Host`, `Origin`, `X-Forwarded-For` (only from trusted proxy),
  `Cookie`, `Authorization`, `X-CSRF-Token`, `X-API-Key`.
- Do not strip `Set-Cookie`; `HttpOnly`, `Secure`, `SameSite` are set by FastAPI.
- Static host CSP suggestion (adjust for your exact origins):
  ```
  Content-Security-Policy: default-src 'self'; connect-src 'self' https://api.your-domain.example https://*.googleapis.com https://*.gstatic.com; img-src 'self' data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; script-src 'self'; frame-ancestors 'none'
  ```
- Colab notebooks call the same HTTPS API with scoped worker tokens; never
  expose those tokens to browser code or logs.

## 7. CI pipeline

`.github/workflows/ci.yml` runs on push/PR with **no deployment step**:

- backend: pip install, `pip check`, env validation, `pytest -q`
- frontend: `npm ci`, `npm run typecheck`, `npm test`, `npm run build`
- migrations: `alembic upgrade head` → startup check → `downgrade -1` →
  `upgrade head` → `alembic heads` on an ephemeral SQLite DB
- dependency audit: `pip-audit` and `npm audit --omit=dev --audit-level=high`
  (advisory, non-blocking)
- docker build validation for both images (`push: false`)

`.github/dependabot.yml` checks Python/npm/Docker/GitHub Actions weekly. No
credentials or deploy keys are used in CI.

## 8. Post-deploy verification checklist

- [ ] `/api/health/live` and `/api/health/ready` return 200
- [ ] `X-RateLimit-Backend` is `redis` (multi-instance) or explicit fallback
- [ ] Security headers present (`nosniff`, `DENY`, CSP, HSTS)
- [ ] Login works over HTTPS; cookies are `HttpOnly; Secure; SameSite`
- [ ] CSRF header sent on mutations; cross-origin write blocked
- [ ] `CORS_ORIGINS` and `TRUSTED_HOSTS` match exact domains
- [ ] `/api/settings/public` shows `demo_mode: false`, `auth_required: true`
- [ ] Migration revision matches `alembic heads` and matches local DB counts
- [ ] Scheduled job ran once (check audit/source_runs); no duplicate schedulers
- [ ] PostgreSQL backup exists and a test restore succeeded
