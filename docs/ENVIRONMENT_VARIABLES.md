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
| TRUSTED_HOSTS | Allowed Host headers | Yes (prod) | `marketpulseai-2jv4.onrender.com` | backend host | TrustedHostMiddleware | include backend domain |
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
