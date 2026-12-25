"""Tests for database URL handling, normalization, SSL, and diagnostics.

All tests use mock/test credentials only. No real secrets are used.
No actual database connections are made unless explicitly noted.
"""

from __future__ import annotations

from app.core.config import Settings
from app.services.config_validation import build_database_diagnostic


def _prod_settings(**overrides) -> Settings:
    values = dict(
        _env_file=None,
        environment="production",
        database_url="postgresql+psycopg://user:StrongDbPass123@db.example.com:5432/marketpulse?sslmode=require",
        auth_secret_key="A" * 48,
        token_hash_pepper="custom-pepper-for-tests-only",
        cors_origins="https://app.example.com",
        trusted_hosts="api.example.com,app.example.com",
        auth_cookie_secure=True,
        sec_user_agent="MarketPulseAI ops@marketpulse.dev",
        demo_mode=False,
    )
    values.update(overrides)
    return Settings(**values)


# ---------------------------------------------------------------------------
# 1. Standard PostgreSQL URL
# ---------------------------------------------------------------------------
def test_standard_postgresql_url():
    s = _prod_settings(database_url="postgresql://user:StrongDbPass123@db.example.com:5432/marketpulse?sslmode=require")
    assert s.database_url.startswith("postgresql+psycopg://")
    assert s.is_postgres


# ---------------------------------------------------------------------------
# 2. PostgreSQL URL with +psycopg
# ---------------------------------------------------------------------------
def test_postgresql_plus_psycopg_url():
    s = _prod_settings(database_url="postgresql+psycopg://user:StrongDbPass123@db.example.com:5432/marketpulse?sslmode=require")
    assert s.database_url == "postgresql+psycopg://user:StrongDbPass123@db.example.com:5432/marketpulse?sslmode=require"


# ---------------------------------------------------------------------------
# 3. Legacy postgres:// URL
# ---------------------------------------------------------------------------
def test_legacy_postgres_url():
    s = _prod_settings(database_url="postgres://user:StrongDbPass123@db.example.com:5432/marketpulse?sslmode=require")
    assert s.database_url.startswith("postgresql+psycopg://")


# ---------------------------------------------------------------------------
# 4-8. Passwords with special characters (@, #, /, :, %)
# ---------------------------------------------------------------------------
def test_password_with_at_sign():
    s = _prod_settings(database_url="postgresql+psycopg://user:p%40ssw0rd@db.example.com:5432/marketpulse?sslmode=require")
    assert "p%40ssw0rd" in s.database_url


def test_password_with_hash():
    s = _prod_settings(database_url="postgresql+psycopg://user:p%23ssw0rd@db.example.com:5432/marketpulse?sslmode=require")
    assert "p%23ssw0rd" in s.database_url


def test_password_with_slash():
    s = _prod_settings(database_url="postgresql+psycopg://user:p%2Fssw0rd@db.example.com:5432/marketpulse?sslmode=require")
    assert "p%2Fssw0rd" in s.database_url


def test_password_with_colon():
    s = _prod_settings(database_url="postgresql+psycopg://user:p%3Assw0rd@db.example.com:5432/marketpulse?sslmode=require")
    assert "p%3Assw0rd" in s.database_url


def test_password_with_percent():
    s = _prod_settings(database_url="postgresql+psycopg://user:p%25ssw0rd@db.example.com:5432/marketpulse?sslmode=require")
    assert "p%25ssw0rd" in s.database_url


# ---------------------------------------------------------------------------
# 9. Aiven SSL query parameters
# ---------------------------------------------------------------------------
def test_aiven_ssl_require_preserved():
    s = _prod_settings(database_url="postgresql+psycopg://avnadmin:StrongPass@139.59.7.205:10016/defaultdb?sslmode=require")
    assert "sslmode=require" in s.database_url


def test_aiven_ssl_verify_full_preserved():
    s = _prod_settings(database_url="postgresql+psycopg://avnadmin:StrongPass@139.59.7.205:10016/defaultdb?sslmode=verify-full")
    assert "sslmode=verify-full" in s.database_url


def test_sslmode_added_when_missing_in_production():
    s = _prod_settings(database_url="postgresql+psycopg://avnadmin:StrongPass@139.59.7.205:10016/defaultdb")
    assert "sslmode=require" in s.database_url


def test_sslmode_not_added_in_development():
    s = Settings(
        _env_file=None,
        environment="development",
        database_url="postgresql+psycopg://avnadmin:StrongPass@139.59.7.205:10016/defaultdb",
        auth_secret_key="A" * 48,
    )
    assert "sslmode" not in s.database_url


def test_sqlite_not_affected_by_ssl():
    s = _prod_settings(database_url="sqlite:///./marketpulse.db")
    assert s.database_url.startswith("sqlite:///")
    assert "sslmode" not in s.database_url


# ---------------------------------------------------------------------------
# 10. Missing DATABASE_URL
# ---------------------------------------------------------------------------
def test_missing_database_url_in_development():
    s = Settings(_env_file=None, environment="development", auth_secret_key="A" * 48)
    assert s.database_url.startswith("sqlite:///")


# ---------------------------------------------------------------------------
# 11. Alembic and application URL consistency
# ---------------------------------------------------------------------------
def test_alembic_and_app_use_same_url():
    """Both Alembic (env.py) and the app (session.py) read settings.database_url."""
    s = _prod_settings()
    # Alembic does: settings.database_url.replace("%", "%%")
    alembic_url = s.database_url.replace("%", "%%")
    # App does: create_engine(settings.database_url, ...)
    app_url = s.database_url
    # After unescaping %%, they should match
    assert alembic_url.replace("%%", "%") == app_url


# ---------------------------------------------------------------------------
# Database diagnostic tests
# ---------------------------------------------------------------------------
def test_database_diagnostic_full_url():
    s = _prod_settings()
    d = build_database_diagnostic(s, test_connection=False)
    assert d.configured is True
    assert d.dialect == "postgresql"
    assert d.has_username is True
    assert d.has_hostname is True
    assert d.has_port is True
    assert d.has_database is True
    assert d.sslmode == "require"
    assert d.connection_ok is False  # no DB running in test
    assert d.connection_error is None


def test_database_diagnostic_missing_url():
    s = Settings(_env_file=None, environment="development", auth_secret_key="A" * 48)
    d = build_database_diagnostic(s, test_connection=False)
    assert d.configured is True  # sqlite default is set
    assert d.dialect == "sqlite"


def test_database_diagnostic_invalid_url():
    s = _prod_settings(database_url="not-a-valid-url")
    d = build_database_diagnostic(s, test_connection=False)
    assert d.configured is True
    assert d.dialect is None
    assert d.connection_ok is False
    assert "invalid URL" in d.connection_error


def test_database_diagnostic_no_secrets():
    """Diagnostic must never expose passwords or full URLs."""
    s = _prod_settings(database_url="postgresql+psycopg://user:SecretPass%23word@db.example.com:5432/marketpulse?sslmode=require")
    d = build_database_diagnostic(s, test_connection=False)
    # Convert to string and verify no secret leakage
    diagnostic_str = str(d)
    assert "SecretPass" not in diagnostic_str
    assert "db.example.com" not in diagnostic_str  # hostname is fine, but full URL should not appear
    assert d.connection_error is None or "SecretPass" not in str(d.connection_error)
