# Deployment

## Backend (Render)
- Root: `backend`
- Runtime: Python 3.12 (`PYTHON_VERSION=3.12.7`)
- Build: `pip install -r requirements.txt`
- Start: `alembic upgrade head && python -m app.cli seed && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
- Health check: set Render **Health Check Path** to `/api/health/live` (liveness never 503s
  during rolling deploys). `/api/health/ready` additionally verifies DB + Alembic head and is
  intended for internal readiness/UptimeRobot checks; it tolerates a DB that is ahead of the
  deployed code during additive forward migrations.
- Set all required env vars (secrets in Render env, not in git). `SEC_USER_AGENT` must use a
  real contact domain (not `example.com`/`your-domain.example`) or production startup fails
  environment validation.
- After pushing a migration, verify `GET /api/health/ready` returns `200` with the new head;
  if it reports a migration mismatch, run `alembic upgrade head` against the production DB
  and redeploy the backend so code and schema share the same head.

## Frontend (Vercel)
- Root: `frontend`
- Build: `npm ci && npm run build` (Vite)
- Env: `VITE_API_BASE_URL=https://<backend>/api`
- `frontend/vercel.json` rewrites `/api/*` to backend and SPA fallback to `/index.html`.

## Workers/Scheduler
- Optional separate process: `python -m app.workers.run_scheduler`
- Or `SCHEDULER_ENABLED=true` in backend process (single instance only).

## Telegram webhook
- Register after backend is live:
  `POST https://api.telegram.org/bot<TOKEN>/setWebhook` with `url=https://<backend>/api/telegram/webhook` and `secret_token=<TELEGRAM_WEBHOOK_SECRET>`.

## CORS/HTTPS
- Set `CORS_ORIGINS` to exact frontend URL.
- Set `TRUSTED_HOSTS` to backend hostname **and** every `CORS_ORIGINS` hostname
  (production startup validates that CORS origins are trusted hosts).
- Render automatically sets `RENDER_EXTERNAL_HOSTNAME`; the backend trusts that
  exact hostname so Render's `/api/health/live` probe returns `200` rather than
  `400 Bad Request` from `TrustedHostMiddleware`.
- Use HTTPS everywhere in production.
