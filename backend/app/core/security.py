"""Unified authentication and secret handling.

Resolution order for dashboard/API requests:
1. ``Authorization: Bearer <access JWT>`` (session-bound, revocable).
2. ``mp_access`` HttpOnly cookie (with double-submit CSRF on unsafe methods).
3. ``X-API-Key``: legacy env OWNER key, or a hashed scoped personal key row.
4. Explicit development fallback (never in production, never when auth is enabled).

Colab research workers continue to authenticate with scoped, hashed bearer
tokens (``api_tokens`` with ``kind='worker'``) or the documented bootstrap env
token. Plaintext tokens are never logged or returned after creation.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass, field
from urllib.parse import urlparse

from datetime import datetime, timezone

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.rbac import (
    Permission,
    permissions_for_role,
    permissions_for_scopes,
    require_permission,
    route_required_permission,
)
from app.core.rate_limit import RateLimitService
from app.core.tokens import (
    ACCESS_COOKIE,
    CSRF_COOKIE,
    REFRESH_COOKIE,
    hash_token as digest_token,
    verify_csrf_token,
)
from app.db.session import get_db
from app.models.user import ApiToken, BOOTSTRAP_OWNER_ID, User
from app.services.audit import audit_request
from app.services.auth import resolve_access_token

TOKEN_HASH_PEPPER = "marketpulse-token-v1"  # historical default; override via TOKEN_HASH_PEPPER
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def hash_token(token: str, settings: Settings | None = None) -> str:
    pepper = (settings or get_settings()).token_hash_pepper or TOKEN_HASH_PEPPER
    return hmac.new(pepper.encode(), token.encode(), hashlib.sha256).hexdigest()


def generate_token(prefix: str = "mp") -> str:
    return f"{prefix}_{secrets.token_urlsafe(40)}"


def constant_time_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


@dataclass
class AuthContext:
    kind: str  # "user" | "app" | "personal-key" | "experiment" | "anonymous-dev"
    scopes: frozenset[str]
    token_name: str | None = None
    permissions: frozenset[str] = field(default_factory=frozenset)
    user_id: str | None = None
    actor: str = "system"
    session_id: str | None = None
    token_id: str | None = None
    auth_method: str = "none"
    csrf_required: bool = False
    allow_any_worker: bool = False


# This project's own Vercel deployments (production alias + preview
# subdomains like marketpulseai-gamma.vercel.app) are trusted origins even
# when CORS_ORIGINS on the host only lists the production domain.
VERCEL_PROJECT_ORIGIN = re.compile(r"^marketpulseai[\w-]*\.vercel\.app$")
RENDER_PROJECT_ORIGIN = re.compile(r"^[a-z][a-z0-9-]*\.onrender\.com$")


def _cors_origin_allowed(origin: str, settings: Settings) -> bool:
    parsed = urlparse(origin)
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if parsed.scheme == "https" and VERCEL_PROJECT_ORIGIN.match(host):
        return True
    if parsed.scheme == "https" and RENDER_PROJECT_ORIGIN.match(host):
        return True
    trusted = {h.lower() for h in settings.trusted_host_list}
    if host in trusted:
        return True
    return origin.rstrip("/") in {o.rstrip("/") for o in settings.cors_origin_list}


def _verify_cookie_csrf(request: Request, session_id: str, settings: Settings) -> None:
    if request.method.upper() not in UNSAFE_METHODS:
        return
    provided = request.headers.get("x-csrf-token")
    csrf_cookie = request.cookies.get(CSRF_COOKIE)
    if not provided:
        audit_request(
            request.state.db if hasattr(request.state, "db") else None,
            request, actor="anonymous", action="auth.csrf", outcome="FAILURE",
            entity_type="request", detail={"method": request.method, "reason": "missing_csrf_header"},
            trust_proxy=settings.trust_proxy_headers,
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF token missing")
    if not verify_csrf_token(session_id, provided, settings):
        audit_request(
            request.state.db if hasattr(request.state, "db") else None,
            request, actor="anonymous", action="auth.csrf", outcome="FAILURE",
            entity_type="request", detail={"method": request.method, "reason": "csrf_token_mismatch"},
            trust_proxy=settings.trust_proxy_headers,
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF token invalid")
    if not csrf_cookie:
        audit_request(
            request.state.db if hasattr(request.state, "db") else None,
            request, actor="anonymous", action="auth.csrf", outcome="FAILURE",
            entity_type="request", detail={"method": request.method, "reason": "csrf_cookie_missing"},
            trust_proxy=settings.trust_proxy_headers,
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF cookie missing")
    if not constant_time_equal(provided, csrf_cookie):
        audit_request(
            request.state.db if hasattr(request.state, "db") else None,
            request, actor="anonymous", action="auth.csrf", outcome="FAILURE",
            entity_type="request", detail={"method": request.method, "reason": "csrf_cookie_mismatch"},
            trust_proxy=settings.trust_proxy_headers,
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF token mismatch")

    origin = request.headers.get("origin")
    if origin and not _cors_origin_allowed(origin, settings):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Origin not allowed")


def _resolve_api_key(
    request: Request,
    x_api_key: str,
    settings: Settings,
    db: Session,
) -> AuthContext:
    # 1. Legacy single owner key (constant-time compare, unchanged behaviour).
    if settings.api_key and constant_time_equal(x_api_key, settings.api_key):
        owner = db.get(User, BOOTSTRAP_OWNER_ID)
        if owner is not None and not owner.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account is inactive")
        return AuthContext(
            kind="app",
            scopes=frozenset({"app:read", "app:write"}),
            permissions=permissions_for_role("OWNER"),
            user_id=BOOTSTRAP_OWNER_ID,
            actor="legacy-api-key",
            auth_method="legacy_api_key",
        )

    # 2. Hashed, scoped personal API keys.
    digest = hash_token(x_api_key, settings)
    row = db.scalar(
        select(ApiToken).where(
            ApiToken.token_hash == digest,
            ApiToken.kind == "personal",
            ApiToken.revoked.is_(False),
        )
    )
    if row is None:
        audit_request(
            db, request, actor="unknown", action="auth.api_key", outcome="FAILURE",
            entity_type="api_token", detail={"method": "x-api-key"},
            trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    from app.db.base import utcnow

    if row.expires_at is not None and _aware(row.expires_at) <= utcnow():
        audit_request(
            db, request, actor="unknown", action="auth.api_key", outcome="FAILURE",
            entity_type="api_token", entity_id=row.id, detail={"reason": "expired"},
            trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="API key expired")

    user = db.get(User, row.user_id) if row.user_id else None
    if user is not None and not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account is inactive")

    row.last_used_at = utcnow()
    db.commit()
    permissions = permissions_for_scopes(row.scopes)
    if user is not None:
        # A personal key can never elevate beyond its owner's role.
        permissions = permissions & permissions_for_role(user.role)
    return AuthContext(
        kind="personal-key",
        scopes=frozenset(row.scopes or []),
        token_name=row.name,
        permissions=permissions,
        user_id=row.user_id,
        actor=f"api-key:{row.name}",
        token_id=row.id,
        auth_method="personal_api_key",
    )


def require_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> AuthContext:
    """Resolve the authenticated principal for dashboard/API requests."""
    request.state.db = db
    ctx: AuthContext | None = None

    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        # Only JWT-shaped tokens are treated as user session tokens; opaque
        # worker tokens fall through to API-key/cookie/dev resolution.
        if token.count(".") == 2:
            resolved = resolve_access_token(db, settings, token)
            ctx = AuthContext(
                kind="user",
                scopes=frozenset({"app:read", "app:write"}),
                permissions=permissions_for_role(resolved.user.role),
                user_id=resolved.user.id,
                actor=resolved.user.email,
                session_id=resolved.session.id,
                auth_method="bearer_access_token",
            )
    if ctx is None and x_api_key:
        ctx = _resolve_api_key(request, x_api_key, settings, db)
    elif ctx is None and settings.cookie_auth_enabled and ACCESS_COOKIE in request.cookies:
        token = request.cookies[ACCESS_COOKIE]
        resolved = resolve_access_token(db, settings, token)
        _verify_cookie_csrf(request, resolved.session.id, settings)
        ctx = AuthContext(
            kind="user",
            scopes=frozenset({"app:read", "app:write"}),
            permissions=permissions_for_role(resolved.user.role),
            user_id=resolved.user.id,
            actor=resolved.user.email,
            session_id=resolved.session.id,
            auth_method="cookie_access_token",
            csrf_required=True,
        )

    if ctx is None:
        if settings.is_production:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication is required on the server",
            )
        if settings.auth_required:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        request.state.auth_warning = "development: API key not configured"
        owner = db.get(User, BOOTSTRAP_OWNER_ID)
        ctx = AuthContext(
            kind="anonymous-dev",
            scopes=frozenset({"app:read", "app:write"}),
            permissions=permissions_for_role("OWNER"),
            user_id=owner.id if owner else BOOTSTRAP_OWNER_ID,
            actor="anonymous-dev",
            auth_method="dev_fallback",
        )

    # Per-user rate limiting for authenticated requests. The middleware
    # already applies an IP-based limit; here we enforce a separate,
    # higher per-user limit so that users sharing an IP (NAT/proxy) are
    # not penalized for each other's traffic.
    if ctx.user_id:
        rate_service = getattr(request.app.state, "rate_limit_service", None)
        if rate_service is not None:
            user_key = f"user:{ctx.user_id}"
            user_limit = settings.rate_limit_per_minute
            allowed, retry_after, remaining, reset = rate_service.allow(user_key, user_limit)
            if not allowed:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded for user",
                    headers={
                        "X-RateLimit-Limit": str(user_limit),
                        "X-RateLimit-Remaining": str(remaining),
                        "X-RateLimit-Reset": str(reset),
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Backend": rate_service.backend,
                    },
                )

    request.state.principal = ctx

    # Central backend policy: every existing route is checked here, so
    # authorization is enforced even if a route forgets an explicit dependency.
    path = request.url.path
    if path.startswith(settings.api_prefix):
        path = path[len(settings.api_prefix):] or "/"
    needed = route_required_permission(request.method, path)
    if needed is not None:
        try:
            require_permission(ctx, needed)
        except HTTPException:
            audit_request(
                db, request, actor=ctx.actor, action="auth.permission_denied", outcome="DENIED",
                entity_type="route", entity_id=f"{request.method} {path}"[:36],
                detail={"permission": needed.value if hasattr(needed, "value") else str(needed)},
                actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
            )
            db.commit()
            raise

    return ctx


def require_experiment_token(
    request: Request,
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> AuthContext:
    """Validate a scoped Colab/research worker bearer token against ApiToken rows or env."""
    request.state.db = db
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization.split(" ", 1)[1].strip()
    digest = hash_token(token, settings)
    from app.db.base import utcnow

    row = db.scalar(
        select(ApiToken).where(
            ApiToken.token_hash == digest,
            ApiToken.revoked.is_(False),
        )
    )
    if row is not None:
        if row.kind != "worker":
            audit_request(
                db, request, actor="unknown", action="auth.worker_token", outcome="FAILURE",
                entity_type="api_token", entity_id=row.id, detail={"reason": "wrong_token_kind"},
                trust_proxy=settings.trust_proxy_headers,
            )
            db.commit()
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid experiment token")
        if row.expires_at is not None and _aware(row.expires_at) <= utcnow():
            audit_request(
                db, request, actor="unknown", action="auth.worker_token", outcome="FAILURE",
                entity_type="api_token", entity_id=row.id, detail={"reason": "expired"},
                trust_proxy=settings.trust_proxy_headers,
            )
            db.commit()
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Experiment token expired")
        row.last_used_at = utcnow()
        ctx = AuthContext(
            kind="experiment",
            scopes=frozenset(row.scopes or []),
            token_name=row.name,
            user_id=row.user_id,
            actor=f"worker:{row.name}",
            token_id=row.id,
            auth_method="hashed_worker_token",
        )
        request.state.principal = ctx
        db.commit()
        return ctx

    if settings.experiment_token and constant_time_equal(token, settings.experiment_token):
        ctx = AuthContext(
            kind="experiment",
            scopes=frozenset({"ml:read", "ml:write"}),
            token_name="env-bootstrap",
            actor="worker:env-bootstrap",
            auth_method="env_bootstrap_worker_token",
            allow_any_worker=True,
        )
        request.state.principal = ctx
        return ctx

    audit_request(
        db, request, actor="unknown", action="auth.worker_token", outcome="FAILURE",
        entity_type="api_token", detail={"reason": "invalid_token"},
        trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid experiment token",
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_scope(ctx: AuthContext, scope: str) -> None:
    if scope not in ctx.scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Token is missing required scope: {scope}",
        )
