"""Offline deployment, container, environment and database-readiness tests."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
import yaml
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.core.config import Settings, get_settings
from app.core.env_validation import validate_environment
from app.core.logging import JsonFormatter
from app.db.session import check_database_connection

ROOT = Path(__file__).resolve().parents[2]


def _alembic_head() -> str:
    cfg = Config(str(ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert len(heads) == 1, f"expected a single alembic head, got {heads}"
    return heads[0]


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


def test_production_environment_validation_fails_closed():
    errors, warnings = validate_environment(_prod_settings())
    assert errors == []
    assert isinstance(warnings, list)

    bad = _prod_settings(auth_secret_key="short", database_url="sqlite:///./prod.db",
                         cors_origins="*", trusted_hosts="*", auth_cookie_secure=False,
                         demo_mode=True, sec_user_agent="MarketPulseAI contact@example.com")
    errors, _ = validate_environment(bad)
    assert len(errors) >= 6
    assert any("AUTH_SECRET_KEY" in e for e in errors)
    assert any("DATABASE_URL" in e for e in errors)
    assert any("CORS_ORIGINS" in e for e in errors)
    assert any("TRUSTED_HOSTS" in e for e in errors)
    assert any("AUTH_COOKIE_SECURE" in e for e in errors)
    assert any("DEMO_MODE" in e for e in errors)
    assert any("SEC_USER_AGENT" in e for e in errors)
    # Validation errors name variables, never secret values.
    assert "short" not in str(errors)

    dev_errors, dev_warnings = validate_environment(Settings(_env_file=None, environment="development"))
    assert dev_errors == []
    assert dev_warnings


def test_postgres_connection_pool_and_timeouts_configured():
    from sqlalchemy.pool import QueuePool

    from app.db.session import build_engine

    pg = _prod_settings(db_pool_size=7, db_max_overflow=4, db_pool_timeout=17,
                        db_pool_recycle=900, db_connect_timeout=6, db_statement_timeout_ms=20000)
    engine = build_engine(pg)
    assert isinstance(engine.pool, QueuePool)
    assert engine.pool.size() == 7
    assert engine.pool._max_overflow == 4
    assert engine.pool._timeout == 17
    assert engine.pool._recycle == 900
    assert engine.dialect.name == "postgresql"
    engine.dispose()

    sqlite_engine = build_engine(Settings(_env_file=None, database_url="sqlite:///./test-pool.db",
                                          db_connect_timeout=9))
    assert sqlite_engine.dialect.name == "sqlite"
    sqlite_engine.dispose()

    # Capture engine kwargs without connecting to a real PostgreSQL server.
    from app.db import session as session_module

    captured = {}
    original = session_module.create_engine

    def fake_create_engine(url, **kwargs):
        captured.update(kwargs)
        return original(
            "sqlite:///:memory:",
            echo=kwargs.get("echo", False),
            pool_pre_ping=kwargs.get("pool_pre_ping", True),
            future=kwargs.get("future", True),
        )

    try:
        session_module.create_engine = fake_create_engine
        build_engine(pg)
    finally:
        session_module.create_engine = original
    assert captured["pool_size"] == 7
    assert captured["max_overflow"] == 4
    assert captured["pool_timeout"] == 17
    assert captured["pool_recycle"] == 900
    assert captured["connect_args"]["connect_timeout"] == 6
    # Timeouts must NOT go in the startup packet ("options"): pooled
    # endpoints (Neon PgBouncer) may reject/hang on startup parameters.
    assert captured["connect_args"] == {"connect_timeout": 6}
    # They are applied via SET on connect instead; GUCs are milliseconds
    # while the idle setting is expressed in seconds.
    from app.db.session import _apply_pg_session_timeouts

    executed: list[str] = []

    class _Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, statement):
            executed.append(statement)

    class _Conn:
        def cursor(self):
            return _Cursor()

        def commit(self):
            pass

        def rollback(self):
            pass

    _apply_pg_session_timeouts(_Conn(), statement_timeout_ms=20000, idle_in_transaction_seconds=300)
    assert executed == [
        "SET statement_timeout = 20000",
        "SET idle_in_transaction_session_timeout = 300000",
    ]


def test_health_endpoints_and_readiness(client, db):
    from sqlalchemy import text

    assert client.get("/api/health/live").json() == {"status": "live"}
    # Metadata.create_all does not create alembic_version. Previous tests may
    # leave this manually-created table behind because it is outside metadata.
    db.execute(text("DROP TABLE IF EXISTS alembic_version"))
    db.commit()
    assert client.get("/api/health/ready").status_code == 503
    head = _alembic_head()
    db.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
    db.execute(text("INSERT INTO alembic_version (version_num) VALUES (:rev)"), {"rev": head})
    db.commit()
    ready = client.get("/api/health/ready")
    assert ready.status_code == 200, ready.text
    assert ready.json()["status"] == "ready"
    assert ready.json()["revision"] == head
    db.execute(text("UPDATE alembic_version SET version_num = 'older_revision'"))
    db.commit()
    assert client.get("/api/health/ready").status_code == 503
    db.execute(text("UPDATE alembic_version SET version_num = :rev"), {"rev": head})
    db.commit()
    legacy = client.get("/api/health").json()
    assert legacy["status"] in {"ok", "degraded"}
    assert legacy["database"] == "ok"
    assert check_database_connection()[0] is True


def test_readiness_tolerates_additive_migrations_ahead_of_deployed_code(client, db, monkeypatch):
    """Rolling deploy: DB at a7c3e9d24f51 while code still expects e9f8a0b1c2d3.

    The forward migration is additive (two new tables), so the older code
    remains fully functional; readiness must not flap 503 during the rollout.
    """
    from alembic.script import ScriptDirectory
    from sqlalchemy import text

    db.execute(text("DROP TABLE IF EXISTS alembic_version"))
    db.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
    db.execute(text("INSERT INTO alembic_version (version_num) VALUES ('a7c3e9d24f51')"))
    db.commit()

    from app.services.health import Config
    from pathlib import Path

    alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    real_script = ScriptDirectory.from_config(Config(str(alembic_ini)))

    class _OlderCodeScript:
        def get_current_head(self):
            return "e9f8a0b1c2d3"

        def __getattr__(self, name):
            return getattr(real_script, name)

    monkeypatch.setattr("app.services.health.ScriptDirectory.from_config", lambda _cfg: _OlderCodeScript())
    resp = client.get("/api/health/ready")
    assert resp.status_code == 200, resp.text
    assert resp.json()["revision"] == "a7c3e9d24f51"


def test_json_log_formatter_includes_correlation_without_secrets():
    from app.services.audit import correlation_var

    token = correlation_var.set("corr-123")
    try:
        record = logging.LogRecord("app.test", logging.WARNING, __file__, 1, "event failed", (), None)
        rendered = json.loads(JsonFormatter().format(record))
        assert rendered["request_id"] == "corr-123"
        assert rendered["component"] == "app.test"
        assert rendered["level"] == "WARNING"
        assert rendered["message"] == "event failed"
    finally:
        correlation_var.reset(token)


def test_docker_and_compose_configuration():
    backend_docker = (ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    frontend_docker = (ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim AS builder" in backend_docker
    assert "FROM python:3.12-slim AS runtime" in backend_docker
    assert "USER appuser" in backend_docker
    assert "HEALTHCHECK" in backend_docker
    assert "uvicorn" in backend_docker and "--workers" in backend_docker
    assert "FROM node:20-alpine AS builder" in frontend_docker
    assert "FROM nginx:1.27-alpine AS runtime" in frontend_docker
    assert "USER nginx" in frontend_docker
    assert "HEALTHCHECK" in frontend_docker
    assert "npm run dev" not in frontend_docker

    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert {"postgres", "redis", "backend", "frontend", "scheduler"} <= set(compose["services"])
    for name in ("postgres", "redis", "backend", "frontend"):
        assert "healthcheck" in compose["services"][name]
    assert "marketpulse_pgdata" in compose["volumes"]
    assert compose["services"]["backend"]["depends_on"]["postgres"]["condition"] == "service_healthy"

    prod = yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    assert prod["services"]["backend"]["environment"]["ENVIRONMENT"] == "production"
    assert "DATABASE_URL:?" in str(prod["x-prod-backend-env"]["DATABASE_URL"])
    assert "AUTH_SECRET_KEY:?" in str(prod["x-prod-backend-env"]["AUTH_SECRET_KEY"])
    assert prod["services"]["frontend"]["ports"] == ["127.0.0.1:${FRONTEND_HOST_PORT:-8080}:8080"]

    nginx = (ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    assert "listen 8080" in nginx and "try_files $uri $uri/ /index.html" in nginx


def test_ci_workflow_and_single_alembic_head():
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    jobs = ci["jobs"]
    assert {"backend", "frontend", "migrations", "dependency-audit", "docker-build-check"} <= set(jobs)
    assert "deploy" not in {step.get("name", "").lower() for job in jobs.values() for step in job["steps"]}
    build_steps = [s for s in jobs["docker-build-check"]["steps"] if "build-push-action" in s.get("uses", "")]
    assert len(build_steps) == 2 and all(s["with"]["push"] is False for s in build_steps)

    cfg = Config(str(ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert len(heads) == 1  # single linear head; revision advances with migrations


def test_documented_environment_and_backup_files_exist():
    docs = ROOT / "docs"
    for name in ("DEPLOYMENT.md", "OPERATIONS.md", "BACKUP_AND_RECOVERY.md", "ENVIRONMENT_VARIABLES.md", "SECURITY.md"):
        path = docs / name
        assert path.exists() and len(path.read_text(encoding="utf-8")) > 1000
    for name in (".env.example", ".env.production.example"):
        assert (ROOT / name).exists()
    assert "pg_dump" in (docs / "BACKUP_AND_RECOVERY.md").read_text(encoding="utf-8")
    assert "pg_restore" in (docs / "BACKUP_AND_RECOVERY.md").read_text(encoding="utf-8")


def test_every_setting_is_in_env_example_and_env_docs():
    """Release-readiness guard: no Settings field may ship undocumented.

    A variable counts as present in .env.example when it appears as an active
    or commented-out assignment (commented form is used for optional nullable
    settings whose empty value must not be exported). Private fields
    (leading underscore) are excluded.
    """
    import re

    expected = {
        name.upper() for name in Settings.model_fields if not name.startswith("_")
    }
    env_text = (ROOT / ".env.example").read_text(encoding="utf-8")
    present = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)\s*=", env_text, re.M))
    missing_env = sorted(expected - present)
    assert not missing_env, f"Settings fields missing from .env.example: {missing_env}"

    docs_text = (ROOT / "docs" / "ENVIRONMENT_VARIABLES.md").read_text(encoding="utf-8")
    missing_docs = sorted(key for key in expected if key not in docs_text)
    assert not missing_docs, f"Settings fields missing from ENVIRONMENT_VARIABLES.md: {missing_docs}"
