# Deployment

## Backend (Render)
- Root: `backend`
- Build: `pip install -r requirements.txt`
- Start: `alembic upgrade head && python -m app.cli seed && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
- Health check: `/api/health/live` or `/api/health/ready`
- Set all required env vars (secrets in Render env, not in git).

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
- Set `TRUSTED_HOSTS` to backend hostname.
- Use HTTPS everywhere in production.
