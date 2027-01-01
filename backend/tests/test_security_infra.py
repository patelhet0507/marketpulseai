"""Rate limiting, security headers, CORS, trusted hosts and audit sanitisation."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.middleware import SecurityMiddleware
from app.core.rate_limit import RateLimitService, make_rate_limit_middleware
from app.main import create_app
from app.services.audit import sanitize_audit_detail


def _settings(**overrides) -> Settings:
    base = dict(
        _env_file=None,
        environment="development",
        rate_limit_enabled=True,
        rate_limit_per_minute=100,
        rate_limit_auth_per_minute=2,
        rate_limit_research_per_minute=3,
        rate_limit_recovery_per_hour=2,
        redis_url=None,
        cors_origins="http://127.0.0.1:5173",
        trusted_hosts="localhost,127.0.0.1,testserver",
        max_request_body_bytes=200,
    )
    base.update(overrides)
    return Settings(**base)


def test_tiered_rate_limits_headers_and_exempt_paths():
    settings = _settings()
    app = FastAPI()
    app.add_middleware(SecurityMiddleware, settings=settings)
    app.middleware("http")(make_rate_limit_middleware(settings))

    @app.get("/api/overview")
    def overview():
        return {"ok": True}

    @app.get("/api/research/evaluation")
    def evaluation():
        return {"ok": True}

    @app.post("/api/auth/login")
    def login():
        return {"ok": True}

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    with TestClient(app) as client:
        first = client.get("/api/overview")
        assert first.status_code == 200
        assert first.headers["X-RateLimit-Limit"] == "100"
        assert first.headers["X-RateLimit-Backend"] == "in-memory"
        assert "X-RateLimit-Remaining" in first.headers and "X-RateLimit-Reset" in first.headers

        for _ in range(10):
            assert client.get("/api/health").status_code == 200

        for _ in range(3):
            assert client.get("/api/research/evaluation").status_code == 200
        limited = client.get("/api/research/evaluation")
        assert limited.status_code == 429
        assert limited.headers["X-RateLimit-Limit"] == "3"
        assert int(limited.headers["Retry-After"]) >= 1

        for _ in range(2):
            assert client.post("/api/auth/login", json={}).status_code == 200
        assert client.post("/api/auth/login", json={}).status_code == 429


def test_redis_backend_and_explicit_fallback_status():
    # No Redis URL -> explicit local in-memory backend.
    local = RateLimitService(_settings())
    assert local.backend == "in-memory"

    # Unreachable Redis -> explicit in-memory fallback status, no crash.
    fallback = RateLimitService(_settings(redis_url="redis://127.0.0.1:1/0"))
    assert fallback.backend == "in-memory-fallback"
    assert fallback.allow("default", "127.0.0.1")[0] is True

    # Deterministic fake Redis backend -> 'redis' status and shared counters.
    class FakeRedisLimiter:
        def __init__(self):
            self.counts: dict[str, int] = {}

        def allow(self, key, limit, window_seconds=60):
            used = self.counts.get(key, 0)
            if used >= limit:
                return False, 30, 0, 30
            self.counts[key] = used + 1
            return True, 0, limit - used - 1, 60

    fake = FakeRedisLimiter()
    service = RateLimitService(_settings())
    service.redis = fake
    service.backend = "redis"
    settings = _settings()
    app = FastAPI()
    app.middleware("http")(make_rate_limit_middleware(settings, service=service))

    @app.get("/api/overview")
    def overview():
        return {"ok": True}

    with TestClient(app) as client:
        assert client.get("/api/overview").headers["X-RateLimit-Backend"] == "redis"
        assert client.get("/api/overview").status_code == 200
        assert fake.counts


def test_security_headers_cors_trusted_hosts_body_limit_and_error_leakage():
    settings = _settings(rate_limit_enabled=False)
    app = FastAPI()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_host_list)
    app.add_middleware(SecurityMiddleware, settings=settings)

    @app.post("/api/echo")
    def echo(payload: dict):
        return {"size": len(str(payload))}

    @app.get("/api/boom")
    def boom():
        return {"status": "ok"}

    with TestClient(app) as client:
        ok = client.post("/api/echo", json={"a": 1}, headers={"Origin": "http://127.0.0.1:5173"})
        assert ok.status_code == 200
        assert ok.headers["X-Content-Type-Options"] == "nosniff"
        assert ok.headers["X-Frame-Options"] == "DENY"
        assert ok.headers["Referrer-Policy"] == "no-referrer"
        assert ok.headers["X-Correlation-ID"]
        assert "default-src 'none'" in ok.headers["Content-Security-Policy"]
        assert ok.headers["Access-Control-Allow-Origin"] == "http://127.0.0.1:5173"
        assert ok.headers["Access-Control-Allow-Credentials"] == "true"

        too_big = client.post("/api/echo", content=b'{"data":"' + b"x" * 500 + b'"}')
        assert too_big.status_code == 413

        disallowed = client.get("/api/boom", headers={"Origin": "https://evil.example"})
        assert disallowed.headers.get("Access-Control-Allow-Origin") is None

        bad_host = client.get("/api/boom", headers={"Host": "evil.example"})
        assert bad_host.status_code == 400

    # Generic 500 handler must not leak exception text.
    from app.core.errors import register_exception_handlers

    err_app = FastAPI()
    register_exception_handlers(err_app)
    err_app.add_middleware(SecurityMiddleware, settings=settings)

    @err_app.get("/api/boom")
    def boom_handled():
        raise RuntimeError("super-secret-internal-detail")

    with TestClient(err_app, raise_server_exceptions=False) as err_client:
        failed = err_client.get("/api/boom")
        assert failed.status_code == 500
        assert "super-secret-internal-detail" not in failed.text
        body = failed.json()
        assert body["error"]["code"] == "INTERNAL_ERROR"
        assert body["success"] is False
        assert body["correlation_id"]
        assert body["error"]["request_id"] == body["correlation_id"]

    app2 = create_app()
    app2.add_middleware(SecurityMiddleware, settings=settings)
    with TestClient(app2) as client2:
        root = client2.get("/")
        assert root.status_code == 200
        assert "api_key" not in root.text.lower() and "auth_secret_key" not in root.text.lower()


def test_audit_sanitization_and_no_secret_leakage():
    detail = {
        "email": "a@example.com",
        "password": "Str0ng-Passphrase!2026",
        "api_key": "mpk_abcdefghijklmnop",
        "authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
        "nested": [{"refresh_token": "mp_refresh_secret"}, {"note": "login ok"}],
    }
    cleaned = sanitize_audit_detail(detail)
    assert cleaned["email"] == "a@example.com"
    assert cleaned["password"] == "[REDACTED]"
    assert cleaned["api_key"] == "[REDACTED]"
    assert cleaned["authorization"] == "[REDACTED]"
    assert cleaned["nested"][0]["refresh_token"] == "[REDACTED]"
    assert cleaned["nested"][1]["note"] == "login ok"
    serialized = str(cleaned)
    assert "Str0ng-Passphrase!2026" not in serialized
    assert "mpk_abcdefghijklmnop" not in serialized


def test_render_external_hostname_trusted_for_health_probes(monkeypatch):
    """Render's injected RENDER_EXTERNAL_HOSTNAME must pass TrustedHostMiddleware."""
    from app import main as main_module

    settings = _settings(
        render_external_hostname="MarketPulseAI-2JV4.onrender.com",
        trusted_hosts="localhost,127.0.0.1,testserver",
        rate_limit_enabled=False,
    )
    assert "marketpulseai-2jv4.onrender.com" in settings.trusted_host_list
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)

    client = TestClient(main_module.create_app())
    ok = client.get("/api/health/live", headers={"Host": "marketpulseai-2jv4.onrender.com"})
    assert ok.status_code == 200
    assert ok.json() == {"status": "live"}
    assert client.get("/api/health/live", headers={"Host": "evil.example"}).status_code == 400

    no_wildcard = _settings(render_external_hostname="*")
    assert "*" not in no_wildcard.trusted_host_list
