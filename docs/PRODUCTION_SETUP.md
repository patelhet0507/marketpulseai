# Production Setup (MarketPulseAI)

## Architecture (actual)
- Frontend: Vite/React SPA (`frontend/`), deployed on Vercel (see `frontend/vercel.json` rewrite/proxy).
- Backend: FastAPI (`backend/app/main.py`), deployed on Render (or any Python host).
- DB: PostgreSQL in production (Neon/Render Postgres). SQLite is local-dev only.
- Migrations: Alembic (`backend/alembic`), run on startup (`alembic upgrade head`).
- Optional Redis: only for distributed rate limiting (in-memory fallback exists).
- Workers/scheduler: `python -m app.workers.run_scheduler` (separate process/profile) or in-process `SCHEDULER_ENABLED`.
- No S3/R2/object storage required.
- Telegram: central bot webhook to backend; private group notifications.
- Email: SMTP (smtplib).

## Fresh production setup (order)
1. Create managed PostgreSQL (Neon). Get `DATABASE_URL` (with SSL). 
2. Create backend host (Render Web Service) pointing to `backend/`.
3. Set backend env vars (see `.env.example` / `docs/ENVIRONMENT_VARIABLES.md`). Mandatory: `ENVIRONMENT=production`, `DATABASE_URL`, `AUTH_SECRET_KEY`, `CORS_ORIGINS`, `TRUSTED_HOSTS`, `FRONTEND_URL`.
4. Set `PLATFORM_OWNER_EMAIL=patelhet.0507@gmail.com` (existing account only) and `CREDENTIAL_ENCRYPTION_KEY`.
5. Set SMTP vars and `PASSWORD_RESET_ENABLED=true`.
6. Set Telegram vars (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_GROUP_CHAT_ID`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_VERIFICATION_SECRET`, `TELEGRAM_MODE=webhook`).
7. Deploy backend. Start command: `alembic upgrade head && python -m app.cli seed && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
8. Run owner bootstrap (idempotent): `python -m app.cli promote-owner --email patelhet.0507@gmail.com` (or rely on startup env).
9. Deploy frontend to Vercel with `VITE_API_BASE_URL=https://<backend>/api`.
10. Register Telegram webhook to `https://<backend>/api/telegram/webhook` with secret token.
11. Verify: `/api/health`, `/api/health/ready`, `/api/health/config`, login, owner role, email reset, Telegram verify/invite.

## Existing-database upgrades
- Always run `alembic upgrade head` before serving traffic.
- Migrations already applied in this project include Telegram identity/group/invite and Angel One-related config is code-only (no Angel One DB migration).
- Never drop/recreate production DB. Back up before major upgrades.

## Validation
- `GET /api/health/live` (liveness)
- `GET /api/health/ready` (DB + migrations)
- `GET /api/health/config` (config report, no secrets; requires API key/admin auth as configured)
