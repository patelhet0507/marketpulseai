# Security — Multi-user Readiness v1

MarketPulse AI is a research platform, not a brokerage. It handles credentials,
per-user private state, external untrusted content and a Colab worker exchange.
Passing tests does **not** make a deployment production-secure; the production
checklist at the end remains mandatory.

## 1. Threat model

| Asset | Threat | Control |
|---|---|---|
| User passwords | Offline DB compromise | bcrypt with SHA-256 pre-hash, per-password salt, policy; no plaintext storage or API exposure |
| Access tokens | Theft / replay | Short-lived signed JWT (`iss`, `aud`, `exp`, `jti`, `sid`, `ver`), session-bound, revoked on logout/deactivation/password change |
| Refresh tokens | Reuse / replay | SHA-256 hashed in `refresh_tokens`, single-use rotation, family revocation on reuse, HttpOnly cookie |
| Private user data (watchlists, notifications, settings, saved research, experiments, personal keys) | IDOR / cross-user access | Server-side `user_id` scoping on every query, ownership checks on mutation, DB constraints/indexes |
| Colab worker tokens | Stolen notebook tokens, cross-worker submission | HMAC-SHA256 hashed, scoped (`ml:read`, `ml:write`), expiry/revocation, worker-identity binding, lease validation, audit |
| Provider/FCM secrets | Leak through logs/frontend/git | Env-only server secrets; `secret_ref` names only; audit sanitisation |
| External news/model text | XSS / prompt injection | Plain-text stripping, strict Pydantic validation, no HTML execution, no privileged LLM tools |
| Multi-instance abuse | Per-process limiter bypass | Optional Redis atomic sliding window with explicit `X-RateLimit-Backend` fallback status |

## 2. Authentication architecture

- **Legacy single-user access preserved:** `API_KEY` maps to the bootstrap
  `OWNER` account (`owner@marketpulse.local`, unusable password hash).
  `EXPERIMENT_TOKEN` and hashed `api_tokens` worker tokens continue to work.
- **Interactive accounts:** `POST /api/auth/login`, `/register` (opt-in via
  `REGISTRATION_ENABLED`), `/refresh`, `/logout`, `/me`, `/change-password`,
  `/password-reset/request`, `/password-reset/confirm`.
- **Cookies:** `mp_access` (HttpOnly), `mp_refresh` (HttpOnly, path `/api/auth`),
  `mp_csrf` (readable by JS for double-submit CSRF). `Secure` defaults to `true`
  in production; `SameSite` configurable (`lax` default).
- **CSRF:** Unsafe methods with cookie auth require `X-CSRF-Token` matching an
  HMAC signed with the session ID, plus Origin allowlisting. Bearer and
  `X-API-Key` clients are not cookie-authenticated.
- **Frontend storage:** no refresh token or long-lived secret in localStorage.
  Access token lives in memory only (15 min default); refresh uses the HttpOnly
  cookie. The legacy `X-API-Key` input remains for single-user deployments.
- **Lockout:** 5 failed logins lock the account for 15 minutes. Login errors are
  generic ("Invalid credentials") and password-recovery requests always return
  the same 202 response regardless of whether the account exists.

### Password recovery status
`POST /api/auth/password-reset/request` returns a generic 202 and records an
audit event. When `PASSWORD_RESET_ENABLED=true` and SMTP is configured
(`SMTP_HOST`/`SMTP_USER`/`SMTP_PASSWORD`/`SMTP_FROM`, backend env only), the
one-time token is emailed to the account owner (with a `/reset-password` link
when `FRONTEND_URL` is set); sending runs as a background task and never
changes the response. Without SMTP, tokens are delivered out-of-band:
`POST /api/auth/users/{id}/reset-token` (OWNER/ADMIN only) returns a one-time
token, consumed by `POST /api/auth/password-reset/confirm` (frontend:
`/forgot-password` and `/reset-password`). `PASSWORD_RESET_ENABLED` is off by
default. Email verification (`is_verified`) is also an architectural hook.

## 3. RBAC roles and permissions

Roles are fixed (`OWNER`, `ADMIN`, `RESEARCHER`, `VIEWER`); permissions are
enforced in `app/core/rbac.py` and checked centrally in `require_api_key` plus
explicit route dependencies. Frontend navigation hiding is UX only.

| Permission | OWNER | ADMIN | RESEARCHER | VIEWER |
|---|---|---|---|---|
| `users:read`, `users:manage` | ✓ | ✓ | — | — |
| `events:manage`, `sources:manage`, `settings:manage`, `audit:read` | ✓ | ✓ | — | — |
| `predictions:create`, `experiments:manage`, `api_keys:manage` | ✓ | ✓ | ✓ | — |
| `events:read`, `predictions:read`, `experiments:read`, `sources:read` | ✓ | ✓ | ✓ | ✓ |
| `watchlists:manage`, `notifications:manage`, `settings:manage_own`, `saved_research:manage` | ✓ | ✓ | ✓ | ✓ |

Hierarchy guards: only OWNER can grant/modify OWNER; ADMIN cannot escalate
their own role, modify OWNER, or deactivate themselves. Personal API-key scopes
are intersected with the owner's role permissions (a key cannot elevate).

## 4. User data isolation

Scoped to the authenticated `user_id`: `watchlists`, `watchlist_items` (via
watchlist ownership), `notifications` (dedup key prefixed with user ID),
`user_settings` (`UNIQUE(user_id, key)`), `saved_research`
(`UNIQUE(user_id, resource_type, resource_id)`), `experiment_runs.owner_user_id`,
`ml_jobs.owner_user_id`, personal `api_tokens`, and `refresh_tokens`.
Missing or foreign objects return the same 404. Global financial events,
instruments, prices, predictions and outcomes remain shared and are not
duplicated per user.

## 5. API keys and Colab workers

- Personal keys (`mpk_...`) are HMAC-SHA256 hashed (`TOKEN_HASH_PEPPER`),
  scoped (`read`, `research`, `app:read`, `app:write`, `admin`), expiring,
  revocable, rotatable, with `last_used_at`/`last_used_ip` and audit records.
  Plaintext is returned once on create/rotate.
- Worker tokens (`api_tokens.kind = 'worker'`) are bound to a worker identity
  (`name`), scoped to `ml:read` / `ml:write`, hashed, and never returned to the
  frontend. Job claim records `claimed_token_id`. Result submission and
  heartbeat check worker identity, `claimed_by`, and unexpired lease; expired
  leases return the job to `PENDING` and reject stale results. Idempotent replay
  of an identical result hash is preserved.

## 6. Rate limiting and abuse protection

Redis atomic sliding window (Lua script) when `REDIS_URL` is configured and
reachable; otherwise an explicit in-memory fallback. Every response carries
`X-RateLimit-Backend` (`redis`, `in-memory`, or `in-memory-fallback`),
`X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, and
`Retry-After` on 429. Tiers: default 240/min (read-heavy dashboard exempted
from write limits), auth 10/min, recovery 5/hour, expensive research 20/min.
`X-Forwarded-For` is ignored unless `TRUST_PROXY_HEADERS=true`.

## 7. Hardening

- `TrustedHostMiddleware`, explicit CORS allowlist with `allow_credentials=true`
  only for cookie sessions, security headers (`nosniff`, `DENY`, `no-referrer`,
  CSP, `no-store` on auth routes, HSTS in production), request body size cap,
  correlation IDs, and a generic 500 handler that never leaks exception text.
- No API endpoint accepts arbitrary file uploads; CSV imports are parsed from
  request JSON text with validation. All SQL uses SQLAlchemy parameter binding.
- Audit logs are append-only by API design, protected by `audit:read`
  (OWNER/ADMIN), and sanitised to redact keys/values containing password,
  token, secret, key, authorization, cookie or credential patterns.
- `AUTH_SECRET_KEY` is required in production; dev uses an ephemeral per-process
  key with a startup warning. Never hardcode secrets.

## 8. Migration and rollback

- Head: `b3e8f12c9d41` (depends on `014772aaaeb8` → `6d1aae669cd4`).
- All changes are additive or backfill NULL ownership columns onto the
  bootstrap OWNER; existing events, prices, predictions, outcomes, watchlists,
  settings and hashed worker tokens are preserved.
- Apply: `cd backend && alembic upgrade head`.
- Rollback of the latest additions: `alembic downgrade 014772aaaeb8`
  (drops `saved_research`, `api_tokens.kind`, `ml_jobs` ownership/token columns,
  and relaxes NOT NULL on backfilled ownership columns). Rolling back further
  drops user accounts and sessions; take a DB backup first.
- If a deployment's `alembic_version` is already `014772aaaeb8` (the previously
  applied security schema), `alembic upgrade head` applies only `b3e8f12c9d41`.
- PostgreSQL migration has **not** been executed in this environment; test it
  on a staging copy before production.

## 9. Known limitations (not production-complete)

- **Email verification is an architectural hook only** (`is_verified` is not
  enforced). Password-reset email delivery exists via SMTP, but resets still
  rely on admins issuing tokens out-of-band when SMTP is not configured.
- **CSRF double-submit protects cookie auth**, but production must terminate
  HTTPS and set exact `TRUSTED_HOSTS` / `CORS_ORIGINS`.
- **FCM device tokens remain plaintext** in `user_settings.push_tokens` because
  delivery requires them; protect database access.
- **No rate-limit persistence across restarts** in the in-memory fallback; Redis
  is required for multi-instance accuracy.
- **Audit log immutability is application-level**, not a DB trigger; a direct DB
  writer can still modify rows. Add DB-level append-only triggers for high
  assurance.
- **No external secret manager, MFA, SSO, session anomaly detection or CAPTCHA.**
- **Colab bootstrap env token remains a shared fallback** for notebook setup;
  prefer per-worker hashed tokens and remove `EXPERIMENT_TOKEN` in production.
- Dependency advisories (`npm audit` / `pip audit`) should be reviewed before
  any public deployment.

## 10. Production checklist

- [ ] `ENVIRONMENT=production`, strong random `AUTH_SECRET_KEY` (>=32 bytes)
- [ ] `API_KEY` rotated or retired; `EXPERIMENT_TOKEN` retired in favour of hashed worker tokens
- [ ] `TOKEN_HASH_PEPPER` set deliberately (changing it invalidates existing token hashes)
- [ ] HTTPS terminated by platform/proxy; `AUTH_COOKIE_SECURE=true`, `CORS_ORIGINS` and `TRUSTED_HOSTS` exact
- [ ] `TRUST_PROXY_HEADERS=true` only behind a trusted proxy
- [ ] PostgreSQL with restricted network access + backups; `alembic upgrade head` verified on staging
- [ ] `REDIS_URL` configured and reachable for multi-instance rate limiting
- [ ] Bootstrap OWNER password remains unusable; create real named accounts with strong passwords
- [ ] `SEC_USER_AGENT` contains a real contact; FCM service account stored only server-side
- [ ] Audit log and token storage access restricted; rotate any credential pasted into notebooks/chat
- [ ] Dependency audits reviewed; no `.env`, DB file or model artifact committed
