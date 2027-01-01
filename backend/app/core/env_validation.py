"""Pre-start environment validation.

Production never starts with placeholder secrets, SQLite, wildcard CORS/hosts,
or missing signing keys. Errors name the variable only - never its value.
"""

from __future__ import annotations

import sys
from urllib.parse import urlparse

from app.core.config import Settings, get_settings


def validate_environment(settings: Settings) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) without leaking any secret values."""
    errors: list[str] = []
    warnings: list[str] = []

    if not settings.is_production:
        if not settings.auth_secret_key:
            warnings.append("AUTH_SECRET_KEY unset: using an ephemeral development key")
        if not settings.is_postgres:
            warnings.append("DATABASE_URL is not PostgreSQL: development/test only")
        return errors, warnings

    if not settings.auth_secret_key or len(settings.auth_secret_key) < 32:
        errors.append("AUTH_SECRET_KEY is required in production (at least 32 characters)")
    if "change-me" in settings.auth_secret_key.lower() or "example" in settings.auth_secret_key.lower():
        errors.append("AUTH_SECRET_KEY contains a placeholder value")

    if not settings.is_postgres:
        errors.append("DATABASE_URL must use postgresql+psycopg in production")
    else:
        parsed = urlparse(settings.database_url.replace("postgresql+psycopg://", "postgresql://"))
        if parsed.hostname in {"localhost", "127.0.0.1"} and ":5432" in (parsed.netloc or ""):
            warnings.append("DATABASE_URL points at localhost; verify the production DB host")
        if parsed.password in {"marketpulse", "postgres", "password", "changeme"}:
            errors.append("DATABASE_URL uses a placeholder/default password")

    origins = settings.cors_origin_list
    if not origins:
        errors.append("CORS_ORIGINS must list exact production frontend origins")
    for origin in origins:
        if origin == "*":
            errors.append("CORS_ORIGINS cannot contain '*' in production")
        elif not origin.startswith("https://"):
            errors.append("CORS_ORIGINS entries must use https:// in production")

    hosts = settings.trusted_host_list
    if not hosts or "*" in hosts:
        errors.append("TRUSTED_HOSTS must list explicit production hostnames")
    for origin in origins:
        host = urlparse(origin).hostname
        if host and host not in hosts:
            errors.append(f"TRUSTED_HOSTS is missing the API/frontend host used by CORS_ORIGINS: {host}")

    if not settings.auth_cookie_secure_effective:
        errors.append("AUTH_COOKIE_SECURE must be true in production")
    if settings.auth_cookie_samesite == "none" and not settings.auth_cookie_secure_effective:
        errors.append("SameSite=none requires Secure cookies")

    if settings.demo_mode:
        errors.append("DEMO_MODE must be false in production (synthetic data must never be served as real)")
    if settings.token_hash_pepper == "marketpulse-token-v1":
        warnings.append("TOKEN_HASH_PEPPER still uses the historical default; rotate deliberately if starting fresh")

    from app.services.provider_config import validate_sec_user_agent

    sec_ok, sec_reason = validate_sec_user_agent(settings.sec_user_agent)
    if not sec_ok:
        errors.append(f"SEC_USER_AGENT is not configured with a real contact: {sec_reason}")

    if settings.telegram_bot_token and len(settings.telegram_bot_token) < 20:
        warnings.append("TELEGRAM_BOT_TOKEN looks too short; verify it was copied from BotFather completely")
    if settings.telegram_bot_token and settings.telegram_mode == "webhook" and not settings.telegram_webhook_secret:
        warnings.append(
            "TELEGRAM_WEBHOOK_SECRET is empty while TELEGRAM_MODE=webhook; "
            "webhook requests will be rejected until a secret is configured"
        )
    if settings.telegram_mode not in {"webhook", "polling"}:
        errors.append("TELEGRAM_MODE must be 'webhook' or 'polling'")
    if settings.api_key and len(settings.api_key) < 24:
        warnings.append("API_KEY is short; use a random key of at least 24 characters")
    if settings.trust_proxy_headers:
        warnings.append("TRUST_PROXY_HEADERS=true: ensure X-Forwarded-For is only set by a trusted proxy")

    # Angel One is optional, but never partially configured in production.
    # Errors name variables only - never credential values.
    a_keys = (
        "ANGELONE_API_KEY", "ANGELONE_CLIENT_CODE",
        "ANGELONE_PIN", "ANGELONE_TOTP_SECRET",
    )
    a_values = (
        settings.angelone_api_key, settings.angelone_client_code,
        settings.angelone_pin, settings.angelone_totp_secret,
    )
    if any(a_values) and not all(a_values):
        missing = [key for key, value in zip(a_keys, a_values) if not value]
        errors.append(f"Angel One is partially configured; missing: {', '.join(missing)}")
    if settings.angelone_enabled and all(a_values):
        if settings.angelone_default_mode not in {"LTP", "QUOTE", "SNAP_QUOTE"}:
            errors.append("ANGELONE_DEFAULT_MODE must be LTP, QUOTE, or SNAP_QUOTE")
        if settings.angelone_preferred_exchange.upper() not in {"NSE", "BSE"}:
            errors.append("ANGELONE_PREFERRED_EXCHANGE must be NSE or BSE")
        if settings.angelone_rate_limit_per_second <= 0:
            errors.append("ANGELONE_RATE_LIMIT_PER_SECOND must be greater than 0")
        if not (0 <= settings.angelone_token_refresh_margin_seconds < 3600):
            errors.append("ANGELONE_TOKEN_REFRESH_MARGIN_SECONDS must be between 0 and 3599")
        if not (5 <= settings.angelone_ws_heartbeat_seconds <= 30):
            errors.append("ANGELONE_WS_HEARTBEAT_SECONDS must be between 5 and 30")
        if settings.angelone_ws_reconnect_max_seconds < 1:
            errors.append("ANGELONE_WS_RECONNECT_MAX_SECONDS must be at least 1")
        if settings.angelone_stream_enabled:
            warnings.append(
                "ANGELONE_STREAM_ENABLED=true: confirm SmartAPI WS v2 text ping/pong "
                "heartbeat behaviour before relying on live streaming in production"
            )

    return errors, warnings


def enforce_environment(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    errors, warnings = validate_environment(settings)
    for warning in warnings:
        print(f"CONFIG WARNING: {warning}", file=sys.stderr)
    if errors:
        for error in errors:
            print(f"CONFIG ERROR: {error}", file=sys.stderr)
        raise RuntimeError(f"Production environment validation failed ({len(errors)} error(s))")


if __name__ == "__main__":
    enforce_environment()
    print("Environment validation passed.")
