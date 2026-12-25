"""Runtime configuration validation/reporting (no secrets exposed)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal
from urllib.parse import urlparse

from sqlalchemy.engine.url import make_url

from app.core.config import Settings
from app.services.provider_config import provider_configuration

Level = Literal["mandatory", "recommended", "optional", "development"]


@dataclass
class ConfigItem:
    key: str
    category: str
    level: Level
    configured: bool
    ok: bool
    message: str
    where_to_set: str = "backend env"
    production_requirement: str = ""


def _is_set(value: str | None) -> bool:
    return bool((value or "").strip())


def _valid_url(value: str, *, https_required: bool = False) -> bool:
    try:
        p = urlparse(value)
    except Exception:
        return False
    if p.scheme not in {"http", "https"} or not p.netloc:
        return False
    if https_required and p.scheme != "https":
        return False
    return True


def build_config_report(settings: Settings) -> dict:
    items: list[ConfigItem] = []
    prod = settings.is_production

    def add(key: str, category: str, level: Level, configured: bool, ok: bool, message: str, *, where: str = "backend env", prod_req: str = ""):
        items.append(ConfigItem(key, category, level, configured, ok, message, where, prod_req))

    # Application
    add("ENVIRONMENT", "application", "mandatory", True, settings.environment in {"development", "test", "production"},
        f"environment={settings.environment}", prod_req="Set to production.")
    add("DATABASE_URL", "database", "mandatory", _is_set(settings.database_url),
        settings.database_url.startswith(("sqlite:///", "postgresql", "postgres://")),
        "PostgreSQL required in production; SQLite allowed for local dev/test only.",
        prod_req="Use managed PostgreSQL URL (Neon/Render Postgres/etc) with SSL as required.")
    add("AUTH_SECRET_KEY", "security", "mandatory", settings.auth_secret_key_set,
        (len(settings.auth_secret_key) >= 32) if settings.auth_secret_key_set else (not prod),
        "JWT signing secret. Required in production (>=32 chars, random).",
        prod_req="Set a long random secret; rotate only with planned token invalidation.")
    add("CREDENTIAL_ENCRYPTION_KEY", "security", "recommended", _is_set(settings.credential_encryption_key),
        True,
        "Fernet key for encrypted provider credentials/Telegram bot tokens. If unset, derived from AUTH_SECRET_KEY.",
        prod_req="Set explicit Fernet key so credential decryption survives secret-rotation planning.")
    add("PLATFORM_OWNER_EMAIL", "security", "recommended", _is_set(settings.platform_owner_email),
        True,
        "Existing account promoted to platform owner+SUPERADMIN at startup (idempotent).",
        prod_req="Set to patelhet.0507@gmail.com (existing account).")

    add("CORS_ORIGINS", "application", "mandatory" if prod else "recommended", _is_set(settings.cors_origins),
        bool(settings.cors_origin_list) and ("*" not in settings.cors_origin_list or not prod),
        f"Allowed origins count={len(settings.cors_origin_list)}. Wildcard blocked in production.",
        prod_req="Set to exact frontend origin(s), e.g. https://your-frontend.vercel.app")
    add("TRUSTED_HOSTS", "application", "mandatory" if prod else "recommended", _is_set(settings.trusted_hosts),
        bool(settings.trusted_host_list),
        f"Trusted hosts count={len(settings.trusted_host_list)}.",
        prod_req="Include backend host (e.g. marketpulseai-2jv4.onrender.com) and localhost for local dev only.")
    add("FRONTEND_URL", "application", "recommended", _is_set(settings.frontend_url),
        (not _is_set(settings.frontend_url)) or _valid_url(settings.frontend_url, https_required=prod),
        "Public frontend URL used for password reset links.",
        prod_req="Set to https://<your-frontend-domain> (no trailing slash).")

    # Auth
    add("REGISTRATION_ENABLED", "auth", "optional", True, True, f"registration_enabled={settings.registration_enabled}")
    add("PASSWORD_RESET_ENABLED", "auth", "optional", True, True, f"password_reset_enabled={settings.password_reset_enabled}")
    add("COOKIE_AUTH_ENABLED", "auth", "optional", True, True, f"cookie_auth_enabled={settings.cookie_auth_enabled}")
    add("AUTH_COOKIE_SECURE", "auth", "recommended" if prod else "optional", True, (settings.auth_cookie_secure_effective or not prod),
        f"cookie_secure_effective={settings.auth_cookie_secure_effective}", prod_req="Must be true in production (HTTPS).")

    # Email
    email_ready = all(_is_set(v) for v in [settings.smtp_host, settings.smtp_user, settings.smtp_password, settings.smtp_from])
    add("SMTP_*", "email", "recommended", email_ready, email_ready or not settings.password_reset_enabled,
        "SMTP configured for password reset / invitation / notification emails." if email_ready else "SMTP not fully configured; email delivery disabled.",
        prod_req="Configure SMTP host/user/password/from for password reset and Telegram invitation emails.")
    add("SMTP_HOST", "email", "recommended", _is_set(settings.smtp_host), True, "SMTP host")
    add("SMTP_PORT", "email", "recommended", True, settings.smtp_port in {25, 465, 587, 2525, 1025}, f"smtp_port={settings.smtp_port}")
    add("SMTP_FROM", "email", "recommended", _is_set(settings.smtp_from), True, "Sender email address")
    add("SMTP_USE_TLS", "email", "recommended", True, True, f"smtp_use_tls={settings.smtp_use_tls}")

    # Telegram
    tg_group = _is_set(settings.telegram_group_chat_id)
    tg_ready = settings.telegram_configured and tg_group
    add("TELEGRAM_BOT_TOKEN", "telegram", "recommended", settings.telegram_configured, True,
        "Central bot token configured." if settings.telegram_configured else "Not configured; Telegram disabled.")
    add("TELEGRAM_BOT_USERNAME", "telegram", "recommended", _is_set(settings.telegram_bot_username), True,
        "Bot username for deep links.")
    add("TELEGRAM_GROUP_CHAT_ID", "telegram", "recommended", tg_group, True,
        "Private group chat id configured." if tg_group else "Not configured; group delivery disabled.")
    add("TELEGRAM_WEBHOOK_SECRET", "telegram", "recommended" if settings.telegram_mode == "webhook" else "optional",
        _is_set(settings.telegram_webhook_secret), (_is_set(settings.telegram_webhook_secret) or settings.telegram_mode != "webhook" or not prod),
        "Webhook secret token for Telegram webhook verification.",
        prod_req="Set a random secret and register webhook with same secret.")
    add("TELEGRAM_VERIFICATION_SECRET", "telegram", "recommended", _is_set(settings.telegram_verification_secret), True,
        "Pepper for verification-code HMAC; falls back to auth secret if unset.")
    add("TELEGRAM_MODE", "telegram", "optional", True, settings.telegram_mode in {"webhook", "polling"},
        f"mode={settings.telegram_mode}")

    # Redis / rate limit
    add("REDIS_URL", "redis", "optional", _is_set(settings.redis_url), True,
        "Redis used for distributed rate limiting when configured; in-memory fallback otherwise.")
    add("RATE_LIMIT_ENABLED", "redis", "recommended", True, True, f"rate_limit_enabled={settings.rate_limit_enabled}")

    # Providers (platform-level)
    prov = provider_configuration(settings)
    for name, info in prov.items():
        add(f"provider:{name}", "providers", "optional", bool(info.get("configured")), True,
            str(info.get("reason") or ""), prod_req="Configure only providers you intend to use.")

    # Angel One (important)
    angelone_ready = all(_is_set(v) for v in [settings.angelone_api_key, settings.angelone_client_code, settings.angelone_pin, settings.angelone_totp_secret])
    add("ANGELONE_*", "market_data", "optional", angelone_ready, True,
        "Angel One configured (primary Indian provider)." if angelone_ready else "Angel One not configured; NSE/BSE falls back to configured fallback provider.")

    # AI/ML
    add("ENABLE_TRANSFORMERS", "ai", "optional", True, True, f"enable_transformers={settings.enable_transformers}")
    add("FINBERT_MODEL_NAME", "ai", "optional", True, True, settings.finbert_model_name)
    add("QWEN_MODEL_NAME", "ai", "optional", True, True, settings.qwen_model_name)

    # Workers
    add("SCHEDULER_ENABLED", "workers", "optional", True, True, f"scheduler_enabled={settings.scheduler_enabled}")

    # Deployment/observability
    add("LOG_FORMAT", "observability", "recommended" if prod else "optional", True, settings.log_format in {"text", "json"},
        f"log_format={settings.log_format}", prod_req="Use json logs in production where possible.")

    mandatory_failures = [asdict(i) for i in items if i.level == "mandatory" and not i.ok]
    recommended_missing = [asdict(i) for i in items if i.level == "recommended" and not i.configured]
    return {
        "environment": settings.environment,
        "ok": len(mandatory_failures) == 0,
        "mandatory_failures": mandatory_failures,
        "recommended_missing": recommended_missing,
        "items": [asdict(i) for i in items],
        "summary": {
            "total": len(items),
            "mandatory_failures": len(mandatory_failures),
            "recommended_missing": len(recommended_missing),
            "configured": sum(1 for i in items if i.configured),
        },
    }


@dataclass
class DatabaseDiagnostic:
    """Sanitized database URL diagnostics - no secrets exposed."""

    configured: bool
    dialect: str | None
    has_username: bool
    has_hostname: bool
    has_port: bool
    has_database: bool
    sslmode: str | None
    connection_ok: bool
    connection_error: str | None


def build_database_diagnostic(settings: Settings, *, test_connection: bool = False) -> DatabaseDiagnostic:
    """Return sanitized database URL diagnostics without exposing credentials.

    Parses DATABASE_URL using SQLAlchemy's URL parser and reports which
    components are present. Never returns the password, full URL, or
    any credential-bearing string.

    If ``test_connection`` is True, attempts a lightweight
    ``SELECT 1`` against the database and reports success/failure
    without leaking error details that could contain credentials.
    """
    database_url = settings.database_url or ""
    configured = bool(database_url.strip())

    if not configured:
        return DatabaseDiagnostic(
            configured=False,
            dialect=None,
            has_username=False,
            has_hostname=False,
            has_port=False,
            has_database=False,
            sslmode=None,
            connection_ok=False,
            connection_error="DATABASE_URL is not set",
        )

    try:
        parsed = make_url(database_url)
    except Exception as exc:
        return DatabaseDiagnostic(
            configured=True,
            dialect=None,
            has_username=False,
            has_hostname=False,
            has_port=False,
            has_database=False,
            sslmode=None,
            connection_ok=False,
            connection_error=f"invalid URL: {type(exc).__name__}",
        )

    drivername = parsed.drivername or ""
    # Extract the base dialect (e.g. "postgresql" from "postgresql+psycopg")
    dialect = drivername.split("+")[0] if "+" in drivername else drivername

    query = dict(parsed.query or {})

    diagnostic = DatabaseDiagnostic(
        configured=True,
        dialect=dialect,
        has_username=bool(parsed.username),
        has_hostname=bool(parsed.host),
        has_port=parsed.port is not None,
        has_database=bool(parsed.database),
        sslmode=query.get("sslmode"),
        connection_ok=False,
        connection_error=None,
    )

    if test_connection:
        try:
            from app.db.session import check_database_connection

            ok, error = check_database_connection()
            diagnostic.connection_ok = ok
            diagnostic.connection_error = None if ok else f"connection failed: {type(Exception(error)).__name__ if error else 'unknown'}"
        except Exception as exc:
            diagnostic.connection_ok = False
            diagnostic.connection_error = f"connection check error: {type(exc).__name__}"

    return diagnostic


def validate_startup(settings: Settings) -> list[str]:
    report = build_config_report(settings)
    errors = [f"{i['key']}: {i['message']}" for i in report["mandatory_failures"]]
    return errors
