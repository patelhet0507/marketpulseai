"""Multi-user authentication service: login, sessions, rotation and recovery."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import get_logger
from app.core.password import (
    PasswordPolicyError,
    hash_password,
    verify_dummy_password,
    verify_password,
)
from app.core.rbac import Role, permissions_for_role
from app.core.tokens import (
    ACCESS_TYPE,
    REFRESH_TYPE,
    create_token,
    decode_token,
    hash_token,
    sign_csrf_token,
)
from app.db.base import new_uuid, utcnow
from app.models.user import (
    BOOTSTRAP_OWNER_ID,
    PasswordResetToken,
    RefreshToken,
    User,
)
from app.services.audit import audit_request

logger = get_logger(__name__)
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@dataclass
class IssuedTokens:
    access_token: str
    refresh_token: str
    csrf_token: str
    session_id: str
    expires_at: object


@dataclass
class ResolvedSession:
    user: User
    session: RefreshToken
    claims: dict


def ensure_bootstrap_owner(db: Session) -> User:
    """Idempotently ensure the legacy owner account exists.

    The account has an unusable password hash (cannot be logged into); access
    is via the legacy ``API_KEY`` / development fallback only.
    """
    owner = db.scalar(select(User).where(User.role == Role.OWNER.value).order_by(User.created_at))
    if owner is not None:
        return owner
    user = db.get(User, BOOTSTRAP_OWNER_ID)
    if user is None:
        user = User(
            id=BOOTSTRAP_OWNER_ID,
            email="owner@marketpulse.local",
            display_name="Owner",
            password_hash="!bootstrap-owner-password-disabled",
            role=Role.OWNER.value,
            is_active=True,
            is_verified=True,
            token_version=0,
            failed_login_count=0,
        )
        db.add(user)
        db.flush()
    return user


def promote_platform_owner(db: Session, email: str) -> User | None:
    """Idempotently promote the EXISTING account with this email to platform
    owner + SUPERADMIN. Never creates a user; returns None if not found.

    Re-running is safe: same user, same id, no duplicates, data preserved.
    Intended to be run by an operator via the CLI (``promote-owner``),
    never exposed as an HTTP endpoint.
    """
    normalized = str(email or "").strip().lower()
    if not normalized:
        return None
    user = db.scalar(select(User).where(func.lower(User.email) == normalized))
    if user is None:
        return None
    user.role = Role.SUPERADMIN.value
    user.is_platform_owner = True
    user.is_active = True
    db.flush()
    return user


def _issue_session(
    db: Session,
    settings: Settings,
    user: User,
    request,
    *,
    family_id: str | None = None,
    replaced_by_id: str | None = None,
) -> IssuedTokens:
    session_id = new_uuid()
    family = family_id or new_uuid()
    access, access_jti, access_expires = create_token(
        settings=settings,
        subject=user.id,
        session_id=session_id,
        token_type=ACCESS_TYPE,
        ttl_seconds=settings.access_token_ttl_seconds,
        role=user.role,
        token_version=user.token_version,
    )
    refresh, _, refresh_expires = create_token(
        settings=settings,
        subject=user.id,
        session_id=session_id,
        token_type=REFRESH_TYPE,
        ttl_seconds=settings.refresh_token_ttl_seconds,
        role=user.role,
        token_version=user.token_version,
    )
    session = RefreshToken(
        id=session_id,
        user_id=user.id,
        family_id=family,
        token_hash=hash_token(refresh),
        replaced_by_id=replaced_by_id,
        expires_at=refresh_expires,
        ip_address=(request.client.host if request.client else None) if request is not None else None,
        user_agent=(request.headers.get("user-agent") or "")[:255] if request is not None else None,
    )
    db.add(session)
    db.flush()
    return IssuedTokens(
        access_token=access,
        refresh_token=refresh,
        csrf_token=sign_csrf_token(session_id, settings),
        session_id=session_id,
        expires_at=access_expires,
    )


def authenticate_user(
    db: Session,
    settings: Settings,
    *,
    email: str,
    password: str,
    request=None,
) -> IssuedTokens:
    normalized = email.strip().lower()
    row = db.scalar(select(User).where(User.email == normalized))
    now = utcnow()

    if row is None:
        verify_dummy_password(password)
        audit_request(
            db, request, actor=normalized or "unknown", action="auth.login", outcome="FAILURE",
            entity_type="user", detail={"reason": "invalid_credentials"},
            trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    if _aware(row.locked_until) and _aware(row.locked_until) > now:
        verify_dummy_password(password)
        audit_request(
            db, request, actor=row.email, action="auth.login", outcome="FAILURE",
            entity_type="user", entity_id=row.id, detail={"reason": "account_locked"},
            actor_user_id=row.id, trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    valid = verify_password(password, row.password_hash)
    if not valid:
        row.failed_login_count += 1
        if row.failed_login_count >= MAX_FAILED_ATTEMPTS:
            row.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
            row.failed_login_count = 0
        audit_request(
            db, request, actor=row.email, action="auth.login", outcome="FAILURE",
            entity_type="user", entity_id=row.id, detail={"reason": "invalid_credentials"},
            actor_user_id=row.id, trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    if not row.is_active:
        audit_request(
            db, request, actor=row.email, action="auth.login", outcome="FAILURE",
            entity_type="user", entity_id=row.id, detail={"reason": "inactive_account"},
            actor_user_id=row.id, trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    row.failed_login_count = 0
    row.locked_until = None
    row.last_login_at = now
    issued = _issue_session(db, settings, row, request)
    audit_request(
        db, request, actor=row.email, action="auth.login", outcome="SUCCESS",
        entity_type="user", entity_id=row.id, detail={"method": "password", "session_id": issued.session_id},
        actor_user_id=row.id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    return issued


def resolve_access_token(db: Session, settings: Settings, token: str) -> ResolvedSession:
    try:
        claims = decode_token(token, settings, expected_type=ACCESS_TYPE)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    session = db.get(RefreshToken, claims["sid"])
    user = db.get(User, claims["sub"])
    now = utcnow()
    if (
        session is None
        or user is None
        or session.revoked_at is not None
        or session.used_at is not None
        or (session.expires_at is None)
        or _aware(session.expires_at) <= now
        or session.user_id != user.id
        or not user.is_active
        or int(user.token_version) != int(claims.get("ver", -1))
        or user.role != claims.get("role")
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session is no longer valid",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return ResolvedSession(user=user, session=session, claims=claims)


def rotate_refresh(
    db: Session,
    settings: Settings,
    refresh_token: str,
    request=None,
) -> IssuedTokens:
    try:
        claims = decode_token(refresh_token, settings, expected_type=REFRESH_TYPE)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token") from exc

    digest = hash_token(refresh_token)
    session = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == digest))
    user = db.get(User, claims["sub"])
    now = utcnow()

    if user is None or not user.is_active or int(user.token_version) != int(claims.get("ver", -1)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")

    if session is None:
        audit_request(
            db, request, actor=user.email, action="auth.refresh", outcome="FAILURE",
            entity_type="user", entity_id=user.id, detail={"reason": "unknown_token"},
            actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")

    if session.used_at is not None or session.revoked_at is not None:
        # Refresh-token reuse: revoke the entire session family.
        families = db.scalars(
            select(RefreshToken).where(RefreshToken.family_id == session.family_id)
        ).all()
        for item in families:
            if item.revoked_at is None:
                item.revoked_at = now
        audit_request(
            db, request, actor=user.email, action="auth.refresh_reuse_detected", outcome="FAILURE",
            entity_type="user", entity_id=user.id,
            detail={"family_id": session.family_id, "revoked_sessions": len(families)},
            actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked")

    if (session.expires_at is None) or _aware(session.expires_at) <= now or session.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token expired")

    session.used_at = now
    issued = _issue_session(db, settings, user, request, family_id=session.family_id, replaced_by_id=session.id)
    audit_request(
        db, request, actor=user.email, action="auth.refresh", outcome="SUCCESS",
        entity_type="user", entity_id=user.id,
        detail={"session_id": issued.session_id, "family_id": session.family_id},
        actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    return issued


def revoke_session(db: Session, session_id: str, *, reason: str = "logout", request=None, settings: Settings | None = None) -> bool:
    session = db.get(RefreshToken, session_id)
    if session is None or session.revoked_at is not None:
        return False
    session.revoked_at = utcnow()
    user = db.get(User, session.user_id)
    audit_request(
        db, request, actor=user.email if user else "system", action="auth.logout",
        outcome="SUCCESS", entity_type="user_session", entity_id=session_id,
        detail={"reason": reason},
        actor_user_id=session.user_id,
        trust_proxy=bool(settings and settings.trust_proxy_headers),
    )
    return True


def revoke_all_user_sessions(db: Session, user_id: str, *, reason: str, request=None, settings: Settings | None = None) -> int:
    now = utcnow()
    sessions = db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
    ).all()
    for session in sessions:
        session.revoked_at = now
    if sessions:
        user = db.get(User, user_id)
        audit_request(
            db, request, actor=user.email if user else "system", action="auth.sessions.revoke_all",
            outcome="SUCCESS", entity_type="user", entity_id=user_id,
            detail={"reason": reason, "count": len(sessions)}, actor_user_id=user_id,
            trust_proxy=bool(settings and settings.trust_proxy_headers),
        )
    return len(sessions)


def change_password(
    db: Session,
    settings: Settings,
    user: User,
    *,
    current_password: str,
    new_password: str,
    request=None,
) -> None:
    if not verify_password(current_password, user.password_hash):
        audit_request(
            db, request, actor=user.email, action="auth.password_change", outcome="FAILURE",
            entity_type="user", entity_id=user.id, detail={"reason": "invalid_current_password"},
            actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    try:
        user.password_hash = hash_password(new_password, settings)
    except PasswordPolicyError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    user.password_changed_at = utcnow()
    user.token_version += 1
    revoke_all_user_sessions(db, user.id, reason="password_changed", request=request, settings=settings)
    audit_request(
        db, request, actor=user.email, action="auth.password_change", outcome="SUCCESS",
        entity_type="user", entity_id=user.id, detail={"token_version": user.token_version},
        actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()


def create_reset_token(db: Session, settings: Settings, user: User, *, requested_by: str, request=None) -> str:
    """Create a one-time recovery token; delivery must be out-of-band."""
    token = secrets.token_urlsafe(40)
    row = PasswordResetToken(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=utcnow() + timedelta(minutes=30),
    )
    db.add(row)
    audit_request(
        db, request, actor=requested_by, action="auth.password_reset.create",
        outcome="SUCCESS", entity_type="user", entity_id=user.id,
        detail={"expires_at": row.expires_at.isoformat(), "delivery": "out_of_band"},
        actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    return token


def consume_reset_token(db: Session, settings: Settings, token: str, new_password: str, request=None) -> None:
    digest = hash_token(token)
    row = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == digest))
    if row is None or row.used_at is not None or row.expires_at is None or _aware(row.expires_at) <= utcnow():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired reset token")
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired reset token")
    try:
        user.password_hash = hash_password(new_password, settings)
    except PasswordPolicyError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    row.used_at = utcnow()
    user.password_changed_at = utcnow()
    user.token_version += 1
    user.failed_login_count = 0
    user.locked_until = None
    revoke_all_user_sessions(db, user.id, reason="password_reset", request=request, settings=settings)
    audit_request(
        db, request, actor=user.email, action="auth.password_reset.confirm", outcome="SUCCESS",
        entity_type="user", entity_id=user.id, detail={"token_id": row.id},
        actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
