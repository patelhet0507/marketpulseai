"""Application settings loaded from environment variables / .env."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, PrivateAttr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Core
    app_name: str = "MarketPulse AI"
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    api_prefix: str = "/api"

    # Database
    database_url: str = f"sqlite:///{(BACKEND_DIR / 'marketpulse.db').as_posix()}"

    @field_validator("database_url")
    @classmethod
    def _normalize_postgres_drivername(cls, v: str) -> str:
        """Normalize database URL drivername so SQLAlchemy 2.x can load it.

        Render/Neon often inject DATABASE_URL as ``postgres://`` or
        ``postgres+psycopg://``. SQLAlchemy 2.x registers the PostgreSQL
        dialect as ``postgresql`` (not ``postgres``), so
        ``postgres+psycopg`` fails with ``NoSuchModuleError`` at Alembic
        startup. Normalize to ``postgresql+psycopg`` here so both Alembic
        and the application engine can load the psycopg v3 dialect.

        IMPORTANT: This uses only string operations on the scheme prefix.
        It never parses or rebuilds the full URL, so credentials (including
        passwords with raw special characters like @, :, /, ?, #) are never
        touched, decoded, or re-encoded. Using SQLAlchemy's make_url() here
        would decode percent-encoded passwords and then fail to re-encode
        them correctly, corrupting the password.
        """
        if not v:
            return v
        # Normalize scheme/drivername prefix only. Credentials and query
        # string are left completely untouched.
        if v.startswith("postgres://"):
            return "postgresql+psycopg://" + v[len("postgres://") :]
        if v.startswith("postgresql://"):
            return "postgresql+psycopg://" + v[len("postgresql://") :]
        # "postgresql+psycopg://" and "postgresql+psycopg2://" are left as-is.
        return v

    @model_validator(mode="after")
    def _ensure_production_ssl(self) -> "Settings":
        """Ensure PostgreSQL connections in production use SSL.

        Aiven (and most managed PostgreSQL providers) require SSL.
        If DATABASE_URL is a PostgreSQL URL in production and no
        ``sslmode`` query parameter is present, add ``sslmode=require``.
        Existing ``sslmode`` values (require, prefer, verify-full, etc.)
        are respected and never overwritten.

        Uses string operations only - never parses or rebuilds the URL -
        so credentials are never touched.

        This runs after field validation so both Alembic and the
        application engine see the same normalized URL.
        """
        if not self.is_production or not self.is_postgres:
            return self
        url = self.database_url
        # Check if sslmode is already present in the query string.
        # We look for "sslmode=" as a query parameter (after ? or &).
        has_sslmode = False
        if "?" in url:
            query_part = url.split("?", 1)[1]
            # Strip fragment if present
            if "#" in query_part:
                query_part = query_part.split("#", 1)[0]
            for param in query_part.split("&"):
                if param.split("=", 1)[0] == "sslmode":
                    has_sslmode = True
                    break
        if not has_sslmode:
            # Append sslmode=require to the query string.
            if "?" in url:
                # Strip fragment first so we insert before it
                base, _, fragment = url.partition("#")
                object.__setattr__(
                    self,
                    "database_url",
                    base + "&sslmode=require" + ("#" + fragment if fragment else ""),
                )
            else:
                object.__setattr__(
                    self,
                    "database_url",
                    url + "?sslmode=require",
                )
        return self

    echo_sql: bool = False
    db_pool_size: int = 10
    db_max_overflow: int = 10
    db_pool_timeout: int = 10
    db_pool_recycle: int = 1800
    db_connect_timeout: int = 10
    db_idle_in_transaction_seconds: int = 60
    db_statement_timeout_ms: int | None = None

    # Logging
    log_format: Literal["text", "json"] = "text"

    # Optional infrastructure
    redis_url: str | None = None

    # Security - legacy single-user credentials (still supported)
    api_key: str = ""
    experiment_token: str = ""
    # Kept at the historical default so existing hashed Colab worker tokens
    # remain valid after upgrade. Override with TOKEN_HASH_PEPPER for new
    # deployments (rotating it invalidates all previously stored token hashes).
    token_hash_pepper: str = "marketpulse-token-v1"

    # Security - multi-user authentication
    # Required in production. In development/test an ephemeral random key is
    # generated per process so tokens do not survive restarts.
    auth_secret_key: str = ""
    # Fernet key (urlsafe base64, 32 bytes) encrypting per-account provider
    # credentials + personal telegram bot tokens at rest. Generate with:
    # python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # If unset, a key is derived from AUTH_SECRET_KEY (set it explicitly in
    # production so credentials survive secret rotation planning).
    credential_encryption_key: str = ""
    # When set, the existing account with this email is promoted to
    # platform owner + SUPERADMIN at startup (idempotent, never creates a
    # user). Set to the operator's registered email in production.
    platform_owner_email: str = ""
    auth_issuer: str = "marketpulse-ai"
    auth_audience: str = "marketpulse-ai-api"
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 604800
    registration_enabled: bool = True
    auth_require_activation: bool = False
    password_reset_enabled: bool = False
    password_min_length: int = 12
    password_max_length: int = 128
    bcrypt_rounds: int = 12
    # SMTP delivery for account recovery emails (password reset tokens).
    # When smtp_host/user/password/from are unset, emails are skipped.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True
    # Public frontend origin used to build password-reset links in emails,
    # e.g. https://your-app.vercel.app (no trailing slash).
    frontend_url: str = ""
    cookie_auth_enabled: bool = True
    auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    auth_cookie_secure: bool | None = None  # defaults to is_production
    auth_cookie_domain: str | None = None
    trusted_hosts: str = "localhost,127.0.0.1,testserver"
    # Automatically set by Render to the service's external hostname.
    render_external_hostname: str = ""
    trust_proxy_headers: bool = False
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    max_request_body_bytes: int = 1_000_000
    security_headers_enabled: bool = True
    hsts_max_age_seconds: int = 31536000

    # Rate limiting
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = 240
    rate_limit_auth_per_minute: int = 10
    rate_limit_recovery_per_hour: int = 5
    rate_limit_research_per_minute: int = 20

    # Data providers
    sec_user_agent: str = "MarketPulseAI contact@example.com"
    enable_gdelt: bool = True
    enable_rss: bool = True
    enable_sec_edgar: bool = True
    enable_fred: bool = False
    enable_yahoo_prices: bool = False
    finnhub_api_key: str = ""
    alpha_vantage_api_key: str = ""
    fred_api_key: str = ""
    x_bearer_token: str = ""
    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    reddit_user_agent: str = "MarketPulseAI/1.0"
    # Angel One SmartAPI (Indian market primary). All secrets backend-only.
    angelone_api_key: str = ""
    angelone_client_code: str = ""
    angelone_pin: str = ""
    angelone_totp_secret: str = ""
    angelone_enabled: bool = True
    angelone_historical_enabled: bool = True
    angelone_stream_enabled: bool = False
    angelone_preferred_exchange: str = "NSE"
    angelone_default_mode: str = "QUOTE"  # LTP|QUOTE|SNAP_QUOTE
    angelone_token_refresh_margin_seconds: int = 300
    angelone_rate_limit_per_second: float = 1.0
    angelone_ws_heartbeat_seconds: int = 10
    angelone_ws_reconnect_max_seconds: int = 120
    http_timeout_seconds: float = 20.0

    # AI
    finbert_model_name: str = "ProsusAI/finbert"
    qwen_model_name: str = "Qwen/Qwen2.5-1.5B-Instruct"
    enable_transformers: bool = False
    model_cache_dir: str = str(BACKEND_DIR / ".model_cache")

    # Notifications
    fcm_enabled: bool = False
    fcm_service_account_json: str = ""
    fcm_project_id: str = ""

    # Telegram intelligence bot (feature is disabled until a token is set;
    # the token is a backend secret and must never reach the frontend)
    telegram_bot_token: str = ""
    # Username (without @) of the single common bot shared by all accounts,
    # used for one-tap t.me deep-link connecting from the web UI.
    telegram_bot_username: str = ""
    telegram_webhook_secret: str = ""
    telegram_mode: str = "webhook"  # webhook (production) | polling (local dev)
    # Centralized notification group (private supergroup chat id, e.g. -1001234567890).
    # Empty = group delivery disabled; per-user DMs via linked chats remain.
    telegram_group_chat_id: str = ""
    # Secret pepper for Telegram verification codes (HMAC). Backend-only.
    telegram_verification_secret: str = ""
    telegram_poll_interval_seconds: int = 30
    telegram_market_scan_interval_minutes: int = 15
    telegram_dispatch_interval_seconds: int = 30
    telegram_normal_batch_delay_minutes: int = 15
    telegram_max_send_attempts: int = 3
    telegram_digest_time: str = "08:00"
    # Daily SEBI disclaimer: sent once per recipient calendar day at this
    # local time (per-user preference timezone, Asia/Kolkata by default).
    telegram_disclaimer_time: str = "08:00"
    telegram_disclaimer_timezone: str = "Asia/Kolkata"
    telegram_disclaimer_interval_minutes: int = 15

    # Behaviour
    demo_mode: bool = False
    scheduler_enabled: bool = False
    ingestion_interval_minutes: int = 30
    evaluation_interval_minutes: int = 60
    price_refresh_interval_minutes: int = 1440
    price_stale_after_days: int = 4
    price_jump_suspect_threshold: float = 0.35
    prediction_expiry_days: int = 90
    evaluation_min_samples: int = 10
    outcome_max_session_shift: int = 3
    auto_seed_on_startup: bool = False

    # Reliability / alerting
    job_retry_base_seconds: int = 30
    job_retry_max_seconds: int = 900
    job_stale_after_seconds: int = 1800
    job_timeout_seconds: int = 600
    scheduler_lease_seconds: int = 300
    colab_max_attempts: int = 3
    alert_repeated_failures: int = 3
    alert_rate_limits: int = 2
    alert_failed_jobs: int = 5
    alert_expired_leases: int = 1
    alert_stale_data_hours: int = 48
    alert_webhook_enabled: bool = False
    alert_webhook_url: str = ""
    alert_webhook_timeout_seconds: float = 5.0

    _ephemeral_secret: str = PrivateAttr(default="")

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
        if self.is_production:
            return [origin for origin in origins if origin != "*"]
        return origins

    @property
    def trusted_host_list(self) -> list[str]:
        hosts = [host.strip() for host in self.trusted_hosts.split(",") if host.strip()]
        # Render sets RENDER_EXTERNAL_HOSTNAME for every web service. Trust that exact
        # hostname so Render's /api/health/live probe is not rejected by TrustedHostMiddleware.
        render_host = self.render_external_hostname.strip().lower()
        if render_host and "*" not in render_host and render_host not in hosts:
            hosts.append(render_host)
        return hosts

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def auth_required(self) -> bool:
        """Whether interactive users must authenticate (legacy API key or accounts)."""
        # registration_enabled only gates the /auth/register endpoint; it does
        # not force authentication of existing endpoints.
        return self.is_production or bool(self.api_key) or bool(self.auth_secret_key_set)

    @property
    def auth_secret_key_set(self) -> bool:
        return bool(self.auth_secret_key)

    @property
    def effective_auth_secret_key(self) -> str:
        if self.auth_secret_key:
            return self.auth_secret_key
        if self.is_production:
            raise RuntimeError("AUTH_SECRET_KEY must be configured in production")
        if not self._ephemeral_secret:
            # Per-process ephemeral key: development tokens cannot be forged
            # across restarts and no secret is hardcoded in source.
            object.__setattr__(self, "_ephemeral_secret", secrets.token_urlsafe(48))
        return self._ephemeral_secret

    @property
    def auth_cookie_secure_effective(self) -> bool:
        return self.auth_cookie_secure if self.auth_cookie_secure is not None else self.is_production

    @property
    def angelone_configured(self) -> bool:
        """Whether Angel One is enabled and has all four backend-only credentials."""
        return bool(
            self.angelone_enabled
            and self.angelone_api_key
            and self.angelone_client_code
            and self.angelone_pin
            and self.angelone_totp_secret
        )

    @property
    def telegram_configured(self) -> bool:
        return bool(self.telegram_bot_token)

    @property
    def auth_optional_in_dev(self) -> bool:
        return self.environment != "production" and not self.api_key

    def provider_flags(self) -> dict[str, bool]:
        return {
            "gdelt": self.enable_gdelt,
            "rss": self.enable_rss,
            "sec_edgar": self.enable_sec_edgar,
            "fred": self.enable_fred,
            "yahoo_prices": self.enable_yahoo_prices,
            "finnhub": bool(self.finnhub_api_key),
            "alpha_vantage": bool(self.alpha_vantage_api_key),
            "x": bool(self.x_bearer_token),
            "reddit": bool(self.reddit_client_id and self.reddit_client_secret),
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
