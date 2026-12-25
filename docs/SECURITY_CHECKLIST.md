# Security Checklist

- [ ] `ENVIRONMENT=production`, debug off.
- [ ] Strong `AUTH_SECRET_KEY` set (secret manager).
- [ ] `CREDENTIAL_ENCRYPTION_KEY` set (Fernet).
- [ ] `DATABASE_URL` uses managed Postgres with SSL.
- [ ] No secrets in frontend `VITE_*` vars.
- [ ] `CORS_ORIGINS` exact, no wildcard.
- [ ] `TRUSTED_HOSTS` set.
- [ ] Cookies secure on HTTPS (`AUTH_COOKIE_SECURE=true` effective).
- [ ] Rate limiting enabled (`RATE_LIMIT_ENABLED=true`); Redis optional.
- [ ] SMTP credentials secret; password reset tokens single-use/expiring.
- [ ] Telegram bot token/webhook/verification secrets backend-only.
- [ ] Telegram invite links emailed only to registered account email, never returned by API; join approval by Telegram numeric user ID only.
- [ ] Angel One credentials backend-only; no trading endpoints.
- [ ] Provider credentials per-account encrypted and masked.
- [ ] Audit logs reviewed (admin actions).
- [ ] Backups enabled for Postgres.
- [ ] Dependencies updated/scanned.
- [ ] `/api/health/config` shows no mandatory failures.
