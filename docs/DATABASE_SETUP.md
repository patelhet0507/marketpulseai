# Database Setup

## Engine
- Production: PostgreSQL (Neon recommended).
- Local dev: SQLite default (`sqlite:///./marketpulse.db`).

## Env
- `DATABASE_URL` e.g. `postgresql+psycopg://USER:PASSWORD@HOST:5432/DB?sslmode=require`
- Pool: `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE`, `DB_CONNECT_TIMEOUT`, `DB_IDLE_IN_TRANSACTION_SECONDS`.

## Migrations
- Alembic config in `backend/alembic`.
- Fresh install: `cd backend && alembic upgrade head && python -m app.cli seed`
- Existing DB: backup first, then `alembic upgrade head`.
- Current head includes Telegram/credential/platform-owner migrations; latest migration chain must be deployed (use `f0a0224+` code for Postgres-safe migration fix).

## Backup/restore (Neon)
- Use Neon backups/point-in-time restore/branching per Neon dashboard.
- Before major migration: create a Neon branch/snapshot backup.

## Verification
- `GET /api/health/ready` returns 200 when DB reachable and migrations applied.
- `GET /api/health/migrations` (auth) shows revision state.
