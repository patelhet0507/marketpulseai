"""Signed JWT access/refresh tokens and CSRF token binding.

Access and refresh tokens are distinct JWT types with issuer, audience,
expiration and unique jti. Refresh tokens are additionally single-use hashes
stored in ``user_sessions``; see ``services.auth`` for rotation logic.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from app.core.config import Settings

ACCESS_TYPE = "access"
REFRESH_TYPE = "refresh"
CSRF_COOKIE = "mp_csrf"
ACCESS_COOKIE = "mp_access"
REFRESH_COOKIE = "mp_refresh"


def hash_token(token: str, pepper: str = "") -> str:
    """HMAC-SHA256 digest for opaque tokens, or SHA-256 for JWTs (already signed)."""
    if pepper:
        return hmac.new(pepper.encode(), token.encode(), hashlib.sha256).hexdigest()
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_token(
    *,
    settings: Settings,
    subject: str,
    session_id: str,
    token_type: str,
    ttl_seconds: int,
    role: str,
    token_version: int,
) -> tuple[str, str, datetime]:
    """Return (encoded_jwt, jti, expires_at)."""
    now = _now()
    expires_at = now + timedelta(seconds=ttl_seconds)
    jti = secrets.token_urlsafe(24)
    claims: dict[str, Any] = {
        "iss": settings.auth_issuer,
        "aud": settings.auth_audience,
        "sub": subject,
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": jti,
        "sid": session_id,
        "typ": token_type,
        "role": role,
        "ver": token_version,
    }
    encoded = jwt.encode(claims, settings.effective_auth_secret_key, algorithm="HS256")
    return encoded, jti, expires_at


def decode_token(token: str, settings: Settings, *, expected_type: str) -> dict[str, Any]:
    """Validate signature, issuer, audience, nbf/exp and token type."""
    try:
        claims = jwt.decode(
            token,
            settings.effective_auth_secret_key,
            algorithms=["HS256"],
            issuer=settings.auth_issuer,
            audience=settings.auth_audience,
            options={"require": ["exp", "iat", "iss", "aud", "sub", "jti", "typ"]},
        )
    except jwt.PyJWTError as exc:
        raise ValueError("Invalid or expired token") from exc
    if claims.get("typ") != expected_type:
        raise ValueError("Unexpected token type")
    return claims


def sign_csrf_token(session_id: str, settings: Settings) -> str:
    """Double-submit CSRF token bound to the session (non-secret, signed)."""
    message = f"csrf:{session_id}".encode()
    return hmac.new(settings.effective_auth_secret_key.encode(), message, hashlib.sha256).hexdigest()


def verify_csrf_token(session_id: str, provided: str | None, settings: Settings) -> bool:
    if not provided:
        return False
    expected = sign_csrf_token(session_id, settings)
    return hmac.compare_digest(expected, provided)
