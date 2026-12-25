# Environment Variable Reference

Backend reads variables from process environment and `backend/.env`
(case-insensitive, `extra="ignore"`). Frontend reads only `VITE_*` variables at
**build time** (`frontend/.env` or host build settings).

Templates:
- Development: [`.env.example`](../.env.example)
- Production: [`.env.production.example`](../.env.production.example)

Validation: `cd backend && python -m app.core.env_validation` (also run
automatically at production startup; fails fast on invalid config, never prints
secret values).

Legend: **Required (prod)** = startup fails without a valid value; **Secret** =
must live in a secret manager / gitignored `.env`.

## Core, logging and database

| Variable | Default | Required (prod) | Secret | Description |
|---|---|---|---|---|
| `ENVIRONMENT` | `development` | Yes (`production`) | — | `development`, `test`, `production` |
| `APP_NAME` | `MarketPulse AI` | No | — | Display name |
| `LOG_LEVEL` | `INFO` | No | — | `DEBUG`/`INFO`/`WARNING`/`ERROR`; use `WARNING` in prod |
| `LOG_FORMAT` | `text` | No | — | `text` or `json` (line-oriented JSON with `correlation_id`) |
| `API_PREFIX` | `/api` | No | — | API route prefix |
| `DATABASE_URL` | `sqlite:///./marketpulse.db` | **Yes** | **Yes** (contains password) | `postgresql+psycopg://user:pass@host:5432/db?sslmode=require`; SQLite dev/test only |
| `ECHO_SQL` | `false` | No | — | SQLAlchemy SQL echo; keep false |
| `DB_POOL_SIZE` | `3` | No | — | PostgreSQL base pool size |
| `DB_MAX_OVERFLOW` | `2` | No | — | Extra connections above pool size |
| `DB_POOL_TIMEOUT` | `30` | No | — | Seconds to wait for a pooled connection |
| `DB_POOL_RECYCLE` | `1800` | No | — | Seconds before recycling connections |
| `DB_CONNECT_TIMEOUT` | `10` | No | — | TCP connect timeout (seconds) |
| `DB_IDLE_IN_TRANSACTION_SECONDS` | `300` | No | — | Seconds before an idle-in-transaction session is killed (returns the connection to the pool) |
| `DB_STATEMENT_TIMEOUT_MS` | unset | No | — | Optional PostgreSQL `statement_timeout` in ms |
| `REDIS_URL` | unset | No (recommended for multi-instance) | **Yes** if credentialed | `redis://...`; enables atomic Redis rate limiting; otherwise explicit in-memory fallback |

## Authentication and cookies

| Variable | Default | Required (prod) | Secret | Description |
|---|---|---|---|---|
| `AUTH_SECRET_KEY` | empty (ephemeral dev key) | **Yes** (>=32 chars) | **Yes** | HS256 signing key for access/refresh JWTs and CSRF tokens; rotating invalidates all sessions |
| `CREDENTIAL_ENCRYPTION_KEY` | empty (derived from `AUTH_SECRET_KEY`) | **Yes** in production | **Yes** | Fernet key encrypting per-account provider credentials and personal Telegram bot tokens at rest; rotating makes stored credentials undecryptable |
| `PLATFORM_OWNER_EMAIL` | empty | No | — | Existing account email promoted to platform owner + SUPERADMIN at startup (idempotent; never creates an account) |
| `AUTH_ISSUER` | `marketpulse-ai` | No | — | JWT `iss` claim |
| `AUTH_AUDIENCE` | `marketpulse-ai-api` | No | — | JWT `aud` claim |
| `ACCESS_TOKEN_TTL_SECONDS` | `900` | No | — | Access JWT lifetime (15 min) |
| `REFRESH_TOKEN_TTL_SECONDS` | `604800` | No | — | Refresh token lifetime (7 days) |
| `REGISTRATION_ENABLED` | `true` | No | — | Enables `POST /api/auth/register` (VIEWER role) |
| `AUTH_REQUIRE_ACTIVATION` | `false` | No | — | New accounts inactive until OWNER/ADMIN activates them |
| `PASSWORD_RESET_ENABLED` | `false` | No | — | Enables one-time reset token workflow (`/auth/password-reset/request` + `/confirm`); tokens are emailed when SMTP is configured, otherwise issued out-of-band by OWNER/ADMIN |
| `SMTP_HOST` | unset | No | Yes if email enabled | SMTP server hostname (backend env only) |
| `SMTP_PORT` | `587` | No | — | SMTP port (`587` STARTTLS or `465` implicit TLS is not used — keep `587`) |
| `SMTP_USER` | unset | No | Yes if email enabled | SMTP username (backend env only) |
| `SMTP_PASSWORD` | unset | No | **Yes** | SMTP password/app password (backend env only, never `VITE_`-prefixed) |
| `SMTP_FROM` | unset | No | Yes if email enabled | From address shown on recovery emails |
| `SMTP_USE_TLS` | `true` | No | — | STARTTLS before login |
| `FRONTEND_URL` | unset | No | — | Public frontend origin for reset links in emails, e.g. `https://your-app.vercel.app` |
| `PASSWORD_MIN_LENGTH` | `12` | No | — | Minimum password length |
| `PASSWORD_MAX_LENGTH` | `128` | No | — | Maximum password length |
| `BCRYPT_ROUNDS` | `12` | No | — | bcrypt cost (clamped 10–16) |
| `COOKIE_AUTH_ENABLED` | `true` | No | — | Enables HttpOnly `mp_access`/`mp_refresh` cookies |
| `AUTH_COOKIE_SECURE` | `true` in prod | **Yes** (`true`) | — | Secure attribute on auth cookies |
| `AUTH_COOKIE_SAMESITE` | `lax` | No | — | `lax`, `strict`, or `none` (none requires Secure) |
| `AUTH_COOKIE_DOMAIN` | unset | No | — | Set only for cross-subdomain cookies |
| `TOKEN_HASH_PEPPER` | `marketpulse-token-v1` | Recommended | **Yes** | HMAC pepper for hashed API/worker tokens; changing invalidates existing token hashes |
| `API_KEY` | empty | No | **Yes** | Legacy single-user `X-API-Key` mapped to bootstrap OWNER |
| `EXPERIMENT_TOKEN` | empty | No | **Yes** | Bootstrap Colab worker bearer token; prefer hashed DB worker tokens |

## Hosts, CORS, transport and rate limiting

| Variable | Default | Required (prod) | Secret | Description |
|---|---|---|---|---|
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | **Yes** | — | Comma-separated exact HTTPS origins; no `*` |
| `TRUSTED_HOSTS` | `localhost,127.0.0.1,testserver` | **Yes** | — | Comma-separated allowed Host headers; no `*` |
| `TRUST_PROXY_HEADERS` | `false` | No | — | Trust `X-Forwarded-For` (only behind a trusted proxy) |
| `MAX_REQUEST_BODY_BYTES` | `1000000` | No | — | Request size cap (413 above limit) |
| `SECURITY_HEADERS_ENABLED` | `true` | No | — | nosniff, DENY, referrer, CSP, no-store, HSTS |
| `HSTS_MAX_AGE_SECONDS` | `31536000` | No | — | HSTS max-age in production |
| `RATE_LIMIT_ENABLED` | `true` | No | — | Enables tiered rate limiting |
| `RATE_LIMIT_PER_MINUTE` | `240` | No | — | Default per-IP limit |
| `RATE_LIMIT_AUTH_PER_MINUTE` | `10` | No | — | Login / registration limit |
| `RATE_LIMIT_RECOVERY_PER_HOUR` | `5` | No | — | Password recovery limit |
| `RATE_LIMIT_RESEARCH_PER_MINUTE` | `20` | No | — | Expensive research endpoints limit |

## Scheduler and background work

| Variable | Default | Required (prod) | Secret | Description |
|---|---|---|---|---|
| `SCHEDULER_ENABLED` | `false` | No | — | In-process APScheduler (use on exactly ONE process) |
| `INGESTION_INTERVAL_MINUTES` | `30` | No | — | `collect_news` interval |
| `EVALUATION_INTERVAL_MINUTES` | `60` | No | — | `evaluate_outcomes` interval |
| `PRICE_REFRESH_INTERVAL_MINUTES` | `1440` | No | — | `refresh_prices` interval |
| `AUTO_SEED_ON_STARTUP` | `false` | No | — | Keep false in production (never auto-seed real DB) |
| `SCHEDULER_LEASE_SECONDS` | `300` | No | — | Scheduler lease TTL; a second process must not take over inside it |
| `JOB_RETRY_BASE_SECONDS` | `30` | No | — | Background-job retry backoff base |
| `JOB_RETRY_MAX_SECONDS` | `900` | No | — | Background-job retry backoff cap |
| `JOB_STALE_AFTER_SECONDS` | `1800` | No | — | Running job older than this is treated as stale/abandoned |
| `JOB_TIMEOUT_SECONDS` | `600` | No | — | Background-job execution timeout |
| `COLAB_MAX_ATTEMPTS` | `3` | No | — | Max attempts for a Colab research job before it fails |

Operational alert thresholds (evaluated by the scheduler/health service):

| Variable | Default | Required (prod) | Secret | Description |
|---|---|---|---|---|
| `ALERT_REPEATED_FAILURES` | `3` | No | — | Consecutive provider failures before an alert |
| `ALERT_RATE_LIMITS` | `2` | No | — | Rate-limit hits in-window before an alert |
| `ALERT_FAILED_JOBS` | `5` | No | — | Failed background jobs before an alert |
| `ALERT_EXPIRED_LEASES` | `1` | No | — | Expired scheduler leases before an alert |
| `ALERT_STALE_DATA_HOURS` | `48` | No | — | Hours without successful ingestion before a stale-data alert |
| `ALERT_WEBHOOK_ENABLED` | `false` | No | — | POST operational alerts to a webhook URL when enabled |
| `ALERT_WEBHOOK_URL` | empty | No | **Yes** (URL may embed a token) | Alert webhook endpoint; keep in secret store, never frontend |
| `ALERT_WEBHOOK_TIMEOUT_SECONDS` | `5.0` | No | — | Alert webhook request timeout |

## External providers and notifications

| Variable | Default | Required (prod) | Secret | Description |
|---|---|---|---|---|
| `SEC_USER_AGENT` | `MarketPulseAI contact@example.com` | **Yes** (real contact) | — | SEC EDGAR requires a real contact address; placeholder domains rejected |
| `ENABLE_GDELT`, `ENABLE_RSS`, `ENABLE_SEC_EDGAR` | `true` | No | — | Toggle free providers |
| `ENABLE_FRED`, `ENABLE_YAHOO_PRICES` | `false` | No | — | Opt-in providers |
| `FINNHUB_API_KEY`, `ALPHA_VANTAGE_API_KEY`, `FRED_API_KEY`, `X_BEARER_TOKEN`, `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` | empty | No | **Yes** | Optional provider credentials |
| `REDDIT_USER_AGENT` | `MarketPulseAI/1.0` | No | — | Reddit UA |
| `HTTP_TIMEOUT_SECONDS` | `20.0` | No | — | Outbound connector timeout |
| `FCM_ENABLED`, `FCM_PROJECT_ID` | `false`, empty | No | — | Firebase server-side push switch and project identifier; keep disabled until validated |
| `FCM_SERVICE_ACCOUNT_JSON` | empty | No | **Yes** | Path to service account or JSON string; backend secret store only, never frontend |

Telegram bot (see `TELEGRAM_BOT_SETUP.md`; feature disabled until a token is set):

| Variable | Default | Required (prod) | Secret | Description |
|---|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | empty | Only to enable bot | **Yes** | BotFather token for the single common bot shared by all accounts; backend env/secret store only, never frontend or git |
| `TELEGRAM_BOT_USERNAME` | empty | No | — | Common bot username without `@` (e.g. `MarketPulseAI_Bot`) enabling one-tap `t.me` deep-link connecting |
| `TELEGRAM_WEBHOOK_SECRET` | empty | Yes in webhook mode | **Yes** | Shared secret Telegram echoes in `X-Telegram-Bot-Api-Secret-Token`; webhook rejects requests without it |
| `TELEGRAM_MODE` | `webhook` | No | — | `webhook` (public HTTPS, production) or `polling` (local development) |
| `TELEGRAM_POLL_INTERVAL_SECONDS` | `30` | No | — | Polling-mode `getUpdates` interval |
| `TELEGRAM_MARKET_SCAN_INTERVAL_MINUTES` | `15` | No | — | Stored-bar market movement scan cadence |
| `TELEGRAM_DISPATCH_INTERVAL_SECONDS` | `30` | No | — | Delivery queue processing cadence |
| `TELEGRAM_NORMAL_BATCH_DELAY_MINUTES` | `15` | No | — | Delay before NORMAL priority alerts are sent (batching) |
| `TELEGRAM_MAX_SEND_ATTEMPTS` | `3` | No | — | Max send attempts per delivery before it is marked failed |
| `TELEGRAM_DIGEST_TIME` | `08:00` | No | — | Local time (per-user timezone) for daily/weekly digests |
| `TELEGRAM_GROUP_CHAT_ID` | empty | No | — | Central private notification group chat id (e.g. `-1001234567890`); empty disables group delivery |
| `TELEGRAM_VERIFICATION_SECRET` | empty | No | **Yes** | Backend-only HMAC pepper for Telegram verification codes |

Price-data honesty notes: there is **no** environment variable that enables
real-time data or official NSE/BSE prices. `ENABLE_YAHOO_PRICES=true` only opts
into the unofficial, delayed Yahoo chart endpoint (set `provider_symbols` on
each instrument first). Official exchange feeds require a licensed endpoint
implemented/configured by the operator with credentials kept in the backend
secret store; until then the coverage API reports
`state=REQUIRES_AUTHORIZATION` for `india_exchange_prices`.

## AI, research and behaviour

| Variable | Default | Required (prod) | Secret | Description |
|---|---|---|---|---|
| `ENABLE_TRANSFORMERS` | `false` | No | — | Heavy ML adapters; off in small containers |
| `FINBERT_MODEL_NAME`, `QWEN_MODEL_NAME` | `ProsusAI/finbert`, `Qwen/Qwen2.5-1.5B-Instruct` | No | — | Model identifiers; no weights downloaded on startup |
| `MODEL_CACHE_DIR` | `./.model_cache` | No | — | Local cache path (ephemeral unless mounted) |
| `DEMO_MODE` | `false` | **Yes** (`false`) | — | Synthetic demo data must be off in production |
| `PRICE_STALE_AFTER_DAYS` | `4` | No | — | Stale bar threshold |
| `PRICE_JUMP_SUSPECT_THRESHOLD` | `0.35` | No | — | Suspect single-bar move |
| `PREDICTION_EXPIRY_DAYS` | `90` | No | — | Prediction expiry window |
| `EVALUATION_MIN_SAMPLES` | `10` | No | — | Minimum sample before showing metrics |
| `OUTCOME_MAX_SESSION_SHIFT` | `3` | No | — | Maximum allowed future-bar shift |

## Frontend (build-time, public only)

| Variable | Default | Required | Secret | Description |
|---|---|---|---|---|
| `VITE_API_BASE_URL` | `http://localhost:8000/api` | **Yes** for deployment | — | Public HTTPS API base URL embedded in the static bundle |
| `VITE_FIREBASE_API_KEY`, `VITE_FIREBASE_AUTH_DOMAIN`, `VITE_FIREBASE_PROJECT_ID`, `VITE_FIREBASE_MESSAGING_SENDER_ID`, `VITE_FIREBASE_APP_ID` | empty | No | — | Public Firebase Web App identifiers, embedded at frontend build time |
| `VITE_FIREBASE_VAPID_KEY` | empty | No | — | Public Web Push certificate key from Firebase console |

Push registration remains disabled and the UI reports `PUSH_NOT_CONFIGURED` unless
both the required frontend Web App/VAPID values and backend `FCM_ENABLED=true` plus
`FCM_SERVICE_ACCOUNT_JSON` are present. Browser permission is not requested while
configuration is missing. Push preference categories, demo opt-in, quiet hours,
read state and delivery status are stored per user. The FCM worker uses its own
`/push/` service-worker scope so it cannot replace the app-shell worker. Test the
permission → subscription → background notification → revocation flow in a
non-production Firebase project before enabling push for users. In-app history
does not require Firebase.

Never put `AUTH_SECRET_KEY`, `API_KEY`, `TOKEN_HASH_PEPPER`,
`EXPERIMENT_TOKEN` or `FCM_SERVICE_ACCOUNT_JSON` in `VITE_*` variables.
