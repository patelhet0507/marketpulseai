# Environment Variables (MarketPulseAI)

Source of truth: `backend/app/core/config.py` (Pydantic settings, env/.env). Backend-only secrets must never go to frontend.

## Backend (Render / backend host)

| Variable | Purpose | Required | Example (safe) | Where obtained | Used by | Production |
|---|---|---|---|---|---|---|
| ENVIRONMENT | Runtime mode | Yes | `production` | You set | config/logging/security | Must be `production` |
| DATABASE_URL | DB connection | Yes | `postgresql+psycopg://user:pass@host:5432/db?sslmode=require` | Neon/Render Postgres dashboard | SQLAlchemy/Alembic | Managed Postgres + SSL |
| AUTH_SECRET_KEY | JWT signing secret | Yes (prod) | long random string | generate (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) | auth tokens | Required, >=32 chars, secret |
| CREDENTIAL_ENCRYPTION_KEY | Fernet key for encrypted provider creds/bot tokens | Recommended | Fernet key | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` | credentials/telegram bot tokens | Set explicitly |
| PLATFORM_OWNER_EMAIL | Promote existing account to owner+SUPERADMIN at startup | Recommended | `patelhet.0507@gmail.com` | your account email | startup bootstrap | Set to existing owner account |
| CORS_ORIGINS | Allowed frontend origins | Yes (prod) | `https://your-app.vercel.app` | your frontend URL | CORS middleware | exact origins, no `*` |
| TRUSTED_HOSTS | Allowed Host headers | Yes (prod) | `marketpulseai-2jv4.onrender.com, your-app.vercel.app` | backend + frontend hostnames | TrustedHostMiddleware | must include backend domain AND every `CORS_ORIGINS` hostname or production startup fails |
| RENDER_EXTERNAL_HOSTNAME | Render's auto-injected service hostname | Auto (Render) | `marketpulseai-2jv4.onrender.com` | set by Render | TrustedHostMiddleware | trusted automatically for Render health checks; no manual entry needed |
| FRONTEND_URL | Public frontend base URL for reset links | Recommended | `https://your-app.vercel.app` | Vercel domain | password reset emails | HTTPS, no trailing slash |
| REGISTRATION_ENABLED | Allow `/auth/register` | No | `true` | you set | auth routes | as desired |
| PASSWORD_RESET_ENABLED | Enable reset email flow | No | `true` | you set | auth routes | true when SMTP set |
| COOKIE_AUTH_ENABLED | Cookie auth | No | `true` | you set | auth | true for browser app |
| AUTH_COOKIE_SECURE | Secure cookies | Recommended (prod) | `true` | you set | auth | true on HTTPS |
| SMTP_HOST | SMTP server | For email | `smtp.gmail.com` | email provider | email.py | required for reset/invite emails |
| SMTP_PORT | SMTP port | For email | `587` | email provider | email.py | 587 TLS / 465 SSL |
| SMTP_USER | SMTP username | For email | `apikey` or email | email provider | email.py | secret |
| SMTP_PASSWORD | SMTP password/app password | For email | app password | email provider | email.py | secret |
| SMTP_FROM | From address | For email | `noreply@yourdomain.com` | email provider | email.py | verified sender |
| SMTP_USE_TLS | STARTTLS | For email | `true` | email provider | email.py | usually true for 587 |
| REDIS_URL | Redis for distributed rate limiting | Optional | `redis://...` | Upstash/Render/Redis host | rate_limit.py | optional |
| TELEGRAM_BOT_TOKEN | Central bot token | For Telegram | `123456:ABC...` | @BotFather | telegram | secret, backend only |
| TELEGRAM_BOT_USERNAME | Bot username (no @) | For Telegram | `MarketPulseBot` | @BotFather | deep links/UI | public-ish but backend config |
| TELEGRAM_GROUP_CHAT_ID | Private group chat id | For group delivery | `-1001234567890` | Telegram | group delivery | backend only |
| TELEGRAM_WEBHOOK_SECRET | Webhook secret token | Recommended | random string | you generate | webhook auth | set + register with Telegram |
| TELEGRAM_VERIFICATION_SECRET | HMAC pepper for verification codes | Recommended | random string | you generate | telegram verification | backend only |
| TELEGRAM_MODE | webhook or polling | No | `webhook` | you set | telegram | webhook in prod |
| TELEGRAM_DISCLAIMER_TIME | Daily SEBI disclaimer send time (recipient local) | No | `08:00` | you set | telegram disclaimer | optional |
| TELEGRAM_DISCLAIMER_TIMEZONE | Fallback timezone for disclaimer delivery dates | No | `Asia/Kolkata` | you set | telegram disclaimer | optional; per-user preference wins |
| TELEGRAM_DISCLAIMER_INTERVAL_MINUTES | Disclaimer scheduler check interval | No | `15` | you set | telegram disclaimer | optional |
| ANGELONE_API_KEY | Angel One SmartAPI key | For Angel One | from portal | SmartAPI portal | angelone | secret |
| ANGELONE_CLIENT_CODE | Angel One client code | For Angel One | your client id | Angel One account | angelone | secret-ish |
| ANGELONE_PIN | Angel One PIN/password for API login | For Angel One | your PIN | Angel One | angelone | secret |
| ANGELONE_TOTP_SECRET | TOTP base32 secret | For Angel One | base32 secret | TOTP setup | angelone | secret |
| FINNHUB_API_KEY | Finnhub key | Optional | key | finnhub.io | connectors | per-account or platform |
| ALPHA_VANTAGE_API_KEY | Alpha Vantage key | Optional | key | alphavantage.co | connectors | optional |
| FRED_API_KEY | FRED key | Optional | key | fred.stlouisfed.org | connectors | optional |
| SEC_USER_AGENT | SEC required contact | Recommended | `MarketPulseAI you@domain.com` | your real contact email | SEC connector | real contact required |

See `.env.example` for the full list (all defaults present in code).

## Frontend (Vercel / frontend host) - PUBLIC ONLY

| Variable | Purpose | Required | Example | Where obtained |
|---|---|---|---|---|
| VITE_API_BASE_URL | Backend API base URL | Yes | `https://marketpulseai-2jv4.onrender.com/api` | your backend URL |
| VITE_FIREBASE_* | Firebase web push public config | Only if push enabled | from Firebase console | Firebase project settings |

**Never put** DB URLs, JWT secrets, SMTP passwords, Telegram bot tokens, Angel One creds, encryption keys, or provider secrets in frontend env.

## Complete settings index (all remaining Settings fields)

Every other `Settings` field, with its code default. Set via environment to override.

| Variable | Default |
|---|---|
| APP_NAME | `MarketPulse AI` |
| LOG_LEVEL | `INFO` |
| API_PREFIX | `/api` |
| ECHO_SQL | `False` |
| DB_POOL_SIZE | `10` |
| DB_MAX_OVERFLOW | `10` |
| DB_POOL_TIMEOUT | `10` |
| DB_POOL_RECYCLE | `1800` |
| DB_CONNECT_TIMEOUT | `10` |
| DB_IDLE_IN_TRANSACTION_SECONDS | `60` |
| DB_STATEMENT_TIMEOUT_MS | *(unset)* |
| LOG_FORMAT | `text` |
| EXPERIMENT_TOKEN | *(unset)* |
| TOKEN_HASH_PEPPER | `marketpulse-token-v1` |
| AUTH_ISSUER | `marketpulse-ai` |
| AUTH_AUDIENCE | `marketpulse-ai-api` |
| ACCESS_TOKEN_TTL_SECONDS | `900` |
| REFRESH_TOKEN_TTL_SECONDS | `604800` |
| AUTH_REQUIRE_ACTIVATION | `False` |
| PASSWORD_MIN_LENGTH | `12` |
| PASSWORD_MAX_LENGTH | `128` |
| BCRYPT_ROUNDS | `12` |
| AUTH_COOKIE_SAMESITE | `lax` |
| AUTH_COOKIE_DOMAIN | *(unset)* |
| TRUST_PROXY_HEADERS | `False` |
| MAX_REQUEST_BODY_BYTES | `1000000` |
| SECURITY_HEADERS_ENABLED | `True` |
| HSTS_MAX_AGE_SECONDS | `31536000` |
| RATE_LIMIT_ENABLED | `True` |
| RATE_LIMIT_PER_MINUTE | `240` |
| RATE_LIMIT_AUTH_PER_MINUTE | `10` |
| RATE_LIMIT_RECOVERY_PER_HOUR | `5` |
| RATE_LIMIT_RESEARCH_PER_MINUTE | `20` |
| ENABLE_GDELT | `True` |
| ENABLE_RSS | `True` |
| ENABLE_SEC_EDGAR | `True` |
| ENABLE_FRED | `False` |
| ENABLE_YAHOO_PRICES | `False` |
| X_BEARER_TOKEN | *(unset)* |
| REDDIT_CLIENT_ID | *(unset)* |
| REDDIT_CLIENT_SECRET | *(unset)* |
| REDDIT_USER_AGENT | `MarketPulseAI/1.0` |
| ANGELONE_ENABLED | `True` |
| ANGELONE_HISTORICAL_ENABLED | `True` |
| ANGELONE_STREAM_ENABLED | `False` |
| ANGELONE_PREFERRED_EXCHANGE | `NSE` |
| ANGELONE_DEFAULT_MODE | `QUOTE` |
| ANGELONE_TOKEN_REFRESH_MARGIN_SECONDS | `300` |
| ANGELONE_RATE_LIMIT_PER_SECOND | `1.0` |
| ANGELONE_WS_HEARTBEAT_SECONDS | `10` |
| ANGELONE_WS_RECONNECT_MAX_SECONDS | `120` |
| HTTP_TIMEOUT_SECONDS | `20.0` |
| FINBERT_MODEL_NAME | `ProsusAI/finbert` |
| QWEN_MODEL_NAME | `Qwen/Qwen2.5-1.5B-Instruct` |
| ENABLE_TRANSFORMERS | `False` |
| MODEL_CACHE_DIR | `D:\projects\marketpulseai\backend\.model_cache` |
| FCM_ENABLED | `False` |
| FCM_SERVICE_ACCOUNT_JSON | *(unset)* |
| FCM_PROJECT_ID | *(unset)* |
| TELEGRAM_POLL_INTERVAL_SECONDS | `30` |
| TELEGRAM_MARKET_SCAN_INTERVAL_MINUTES | `15` |
| TELEGRAM_DISPATCH_INTERVAL_SECONDS | `30` |
| TELEGRAM_NORMAL_BATCH_DELAY_MINUTES | `15` |
| TELEGRAM_MAX_SEND_ATTEMPTS | `3` |
| TELEGRAM_DIGEST_TIME | `08:00` |
| DEMO_MODE | `False` |
| SCHEDULER_ENABLED | `False` |
| INGESTION_INTERVAL_MINUTES | `30` |
| EVALUATION_INTERVAL_MINUTES | `60` |
| PRICE_REFRESH_INTERVAL_MINUTES | `1440` |
| PRICE_STALE_AFTER_DAYS | `4` |
| PRICE_JUMP_SUSPECT_THRESHOLD | `0.35` |
| PREDICTION_EXPIRY_DAYS | `90` |
| EVALUATION_MIN_SAMPLES | `10` |
| OUTCOME_MAX_SESSION_SHIFT | `3` |
| AUTO_SEED_ON_STARTUP | `False` |
| JOB_RETRY_BASE_SECONDS | `30` |
| JOB_RETRY_MAX_SECONDS | `900` |
| JOB_STALE_AFTER_SECONDS | `1800` |
| JOB_TIMEOUT_SECONDS | `600` |
| SCHEDULER_LEASE_SECONDS | `300` |
| COLAB_MAX_ATTEMPTS | `3` |
| ALERT_REPEATED_FAILURES | `3` |
| ALERT_RATE_LIMITS | `2` |
| ALERT_FAILED_JOBS | `5` |
| ALERT_EXPIRED_LEASES | `1` |
| ALERT_STALE_DATA_HOURS | `48` |
| ALERT_WEBHOOK_ENABLED | `False` |
| ALERT_WEBHOOK_URL | *(unset)* |
| ALERT_WEBHOOK_TIMEOUT_SECONDS | `5.0` |
