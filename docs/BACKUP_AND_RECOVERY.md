# Backup and Recovery

Backups protect the scientific record: events, price bars, immutable predictions,
outcomes, users, sessions, settings and audit logs. **Never reset or recreate a
production database.** Preserve existing records on every restore.

## 1. What to back up

| Store | Contents | Method |
|---|---|---|
| Managed PostgreSQL | All tables + Alembic version | Platform automated backups + manual `pg_dump` |
| Local compose PostgreSQL | `marketpulse_pgdata` volume | `pg_dump` (preferred) or volume snapshot while stopped |
| Local SQLite (dev only) | `backend/marketpulse.db` | `sqlite3 .backup` online backup, not raw file copy during writes |
| Secrets / env | `AUTH_SECRET_KEY`, `TOKEN_HASH_PEPPER`, provider keys | Secret manager versioned backups (never in DB dumps or git) |
| Local artifacts | `.data` volume (if used) | Volume snapshot |

Backups of the DB without the signing secrets cannot decrypt/verify sessions,
but users can sign in again after reset; keep secret backups separate and
access-controlled.

## 2. Recommended schedule & retention

| Tier | Frequency | Retention |
|---|---|---|
| Automated managed PITR | Continuous | 7–30 days (provider dependent) |
| Daily logical dump | Daily (off-peak) | 14 daily + 4 weekly + 3 monthly |
| Pre-migration dump | Immediately before `alembic upgrade` | Keep until 7 days after successful upgrade |
| Secret manager versions | On every rotation | 90 days minimum |

Encrypt dumps at rest, restrict access to operators, and verify a restore
**before** relying on any backup. Store at least one copy outside the primary
cloud region/account.

## 3. PostgreSQL backup procedure

```bash
# Export connection details from your secret manager (do not paste into shell history)
export PGHOST=... PGPORT=5432 PGUSER=... PGDATABASE=marketpulse

# Plain custom-format dump (compressed, single transaction, includes Alembic version)
pg_dump --format=custom --no-owner --no-privileges --compress=9 \
  --file="marketpulse-$(date -u +%Y%m%dT%H%M%SZ).dump" "$PGDATABASE"

# Optional encrypted archive
gpg --cipher-algo AES256 --compress-algo 2 --symmetric \
  --output "marketpulse-$(date -u +%Y%m%dT%H%M%SZ).dump.gpg" \
  "marketpulse-$(date -u +%Y%m%dT%H%M%SZ).dump"

# Docker Compose variant
docker compose exec -T postgres pg_dump -U marketpulse -d marketpulse \
  --format=custom --no-owner --no-privileges > marketpulse-local.dump
```

Managed providers (Neon/Supabase/Railway) also offer scheduled backups and
point-in-time recovery; enable them and confirm their retention limits on the
free tier (often short or disabled).

## 4. Restore procedure (to a NEW scratch database first)

**Do not restore over a live database without a fresh verification dump and a
maintenance window.**

```bash
# 1. Create a separate scratch database with the same PostgreSQL major version.
createdb -h "$PGHOST" -U "$PGUSER" marketpulse_restore_check

# 2. Restore into the scratch DB (never drops existing rows in other DBs).
pg_restore --no-owner --no-privileges --single-transaction \
  --dbname=marketpulse_restore_check marketpulse-YYYYMMDDT...dump

# 3. Verify counts, revision and integrity.
psql -h "$PGHOST" -U "$PGUSER" -d marketpulse_restore_check -c \
  "SELECT version_num FROM alembic_version;"
psql -h "$PGHOST" -U "$PGUSER" -d marketpulse_restore_check -c \
  "SELECT (SELECT count(*) FROM news_events) AS events,
          (SELECT count(*) FROM price_bars) AS bars,
          (SELECT count(*) FROM predictions) AS predictions,
          (SELECT count(*) FROM prediction_outcomes) AS outcomes,
          (SELECT count(*) FROM users) AS users,
          (SELECT count(*) FROM audit_logs) AS audit_rows;"

# 4. Verify the application against the scratch DB (read-only checks).
DATABASE_URL='postgresql+psycopg://.../marketpulse_restore_check' \
  python -m app.core.env_validation   # only for production-shaped env
```

For a live recovery, point the backend at the verified restored database (or
perform an RTO-controlled cutover), then confirm `/api/health/ready` and
`alembic current`. If the dump is from an older revision, run
`alembic upgrade head` on the restored DB **after** verifying a copy.

## 5. Local SQLite backup (development only)

```bash
cd backend
python -c "import sqlite3; src=sqlite3.connect('marketpulse.db'); \
  dst=sqlite3.connect('backup.sqlite3'); src.backup(dst); dst.close(); src.close()"
```

Do not ship SQLite backups to production; SQLite is for dev/tests only.

## 6. Backup verification checklist

- [ ] Backup completes with exit code 0 and non-zero size.
- [ ] `pg_restore --list` shows all expected tables including `alembic_version`.
- [ ] Restore into a scratch DB succeeds with `--single-transaction`.
- [ ] `alembic_version` matches the production head (`b3e8f12c9d41` or newer).
- [ ] Row counts match production within the expected delta since backup time.
- [ ] `/api/health/ready` returns `ready` when pointed at the scratch DB.
- [ ] Encryption/passphrase stored in the secret manager and recovery tested.
- [ ] Restore time (RTO) and data loss window (RPO) recorded.

## 7. Recovery checklist

1. Declare incident and freeze schema changes/deploys.
2. Take a **new dump of the damaged DB** (if reachable) before any repair.
3. Identify last known-good backup and record its timestamp (RPO).
4. Restore into a fresh scratch DB; run verification checklist above.
5. Preserve `AUTH_SECRET_KEY` and `TOKEN_HASH_PEPPER` from the secret manager so
   hashed tokens/sessions stay valid; restore them only from controlled backups.
6. Cut over backend to the verified DB (or restore in place during a
   maintenance window after confirming no writes are in flight).
7. Run `alembic current` and `/api/health/ready`; check `/api/health/stats`.
8. Verify login, CSRF, watchlists, notifications, audit log and a Colab job poll.
9. Record root cause and update backup frequency/retention if needed.
