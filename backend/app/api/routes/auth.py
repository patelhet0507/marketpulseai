"""Authentication, sessions, personal API keys and user administration."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.core.config import Settings
from app.core.password import PasswordPolicyError, hash_password, validate_password_strength
from app.core.rbac import (
    API_KEY_SCOPES,
    Permission,
    Role,
    can_manage_role,
    permissions_for_role,
    require_permission,
)
from app.core.security import AuthContext, generate_token, hash_token, require_api_key
from app.core.tokens import ACCESS_COOKIE, CSRF_COOKIE, REFRESH_COOKIE, hash_token as digest_token
from app.db.base import new_uuid, utcnow
from app.models.user import ApiToken, PasswordResetToken, RefreshToken, User
from app.schemas.auth import (
    AuthSessionOut,
    ChangePasswordRequest,
    DisclaimerAckRequest,
    DisclaimerStatusOut,
    EmailNotificationsOut,
    EmailNotificationsUpdate,
    LoginRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    PersonalKeyCreate,
    PersonalKeyCreated,
    PersonalKeyOut,
    ProfileUpdate,
    PublicAuthConfig,
    RefreshRequest,
    RegisterRequest,
    SessionOut,
    UserCreate,
    UserOut,
    UserUpdate,
)
from app.services.audit import audit_request
from app.services.disclaimer import acknowledge_disclaimer, disclaimer_status
from app.services.auth import (
    authenticate_user,
    change_password,
    consume_reset_token,
    create_reset_token,
    ensure_bootstrap_owner,
    revoke_all_user_sessions,
    revoke_session,
    rotate_refresh,
)
from app.services.email import (
    EMAIL_NOTIFICATION_EVENTS,
    get_email_notification_settings,
    queue_email_notification,
    send_password_reset_email,
    set_email_notification_settings,
    smtp_configured,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_auth_cookies(response: Response, issued, settings: Settings) -> None:
    if not settings.cookie_auth_enabled:
        return
    secure = settings.auth_cookie_secure_effective
    samesite = settings.auth_cookie_samesite
    domain = settings.auth_cookie_domain
    response.set_cookie(
        ACCESS_COOKIE, issued.access_token, httponly=True, secure=secure,
        samesite=samesite, path="/api", max_age=settings.access_token_ttl_seconds, domain=domain,
    )
    response.set_cookie(
        REFRESH_COOKIE, issued.refresh_token, httponly=True, secure=secure,
        samesite=samesite, path="/api/auth", max_age=settings.refresh_token_ttl_seconds, domain=domain,
    )
    response.set_cookie(
        CSRF_COOKIE, issued.csrf_token, httponly=False, secure=secure,
        samesite=samesite, path="/api", max_age=settings.access_token_ttl_seconds, domain=domain,
    )


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    for name, path in ((ACCESS_COOKIE, "/api"), (REFRESH_COOKIE, "/api/auth"), (CSRF_COOKIE, "/api")):
        response.delete_cookie(
            name, path=path, domain=settings.auth_cookie_domain,
            secure=settings.auth_cookie_secure_effective, samesite=settings.auth_cookie_samesite,
        )


def _session_out(user: User, issued, ctx: AuthContext) -> AuthSessionOut:
    return AuthSessionOut(
        user=UserOut.model_validate(user),
        permissions=sorted(permissions_for_role(user.role)),
        csrf_token=issued.csrf_token,
        access_token=issued.access_token,
        expires_at=issued.expires_at,
        session_id=issued.session_id,
        auth_method=ctx.auth_method if ctx else "password",
    )


@router.get("/config", response_model=PublicAuthConfig)
def auth_config(settings: SettingsDep):
    return PublicAuthConfig(
        auth_required=settings.auth_required,
        registration_enabled=settings.registration_enabled,
        password_reset_enabled=settings.password_reset_enabled,
        password_min_length=settings.password_min_length,
        cookie_auth_enabled=settings.cookie_auth_enabled,
        cookie_secure=settings.auth_cookie_secure_effective,
        access_token_ttl_seconds=settings.access_token_ttl_seconds,
        roles=[r.value for r in Role],
    )


@router.post("/login", response_model=AuthSessionOut)
def login(payload: LoginRequest, request: Request, response: Response, db: DbSession, settings: SettingsDep, background_tasks: BackgroundTasks):
    issued = authenticate_user(db, settings, email=payload.email, password=payload.password, request=request)
    session_row = db.get(RefreshToken, issued.session_id)
    user = db.get(User, session_row.user_id)
    if user is not None:
        ip = request.client.host if request.client else "unknown"
        queue_email_notification(
            background_tasks, db, settings, user, "login",
            subject="MarketPulse AI sign-in alert",
            text=(
                f"Your MarketPulse AI account ({user.email}) was just signed in to.\n"
                f"Time (UTC): {utcnow().isoformat()}\nIP address: {ip}\n"
                "If this was not you, change your password immediately and review your sessions in Settings > Account & security."
            ),
        )
    _set_auth_cookies(response, issued, settings)
    return _session_out(user, issued, AuthContext(kind="user", scopes=frozenset(), auth_method="password"))


@router.post("/register", response_model=None, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, request: Request, response: Response, db: DbSession, settings: SettingsDep, background_tasks: BackgroundTasks):
    if not settings.registration_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Registration is disabled")
    email = str(payload.email).strip().lower()
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        # Do not reveal account existence through registration either.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unable to create account")
    try:
        validate_password_strength(payload.password, settings)
    except PasswordPolicyError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    is_active = not settings.auth_require_activation
    user = User(
        id=new_uuid(),
        email=email,
        display_name=payload.display_name.strip(),
        password_hash=hash_password(payload.password, settings),
        role=Role.VIEWER.value,
        is_active=is_active,
        is_verified=False,
        token_version=0,
        failed_login_count=0,
        password_changed_at=utcnow(),
        deactivated_at=None if is_active else utcnow(),
    )
    db.add(user)
    audit_request(
        db, request, actor=email, action="auth.user.register", outcome="SUCCESS",
        entity_type="user", entity_id=user.id,
        detail={"role": user.role, "requires_activation": not is_active},
        actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    # Every self-registered user gets their own unique personal API key,
    # delivered once by email (only the hash is stored).
    registration_token = generate_token("mpk")
    key_row = ApiToken(
        id=new_uuid(),
        name="Registration key",
        token_hash=hash_token(registration_token, settings),
        prefix=registration_token[:12],
        kind="personal",
        user_id=user.id,
        scopes=["read", "app:read"],
        expires_at=utcnow() + timedelta(days=90),
    )
    db.add(key_row)
    audit_request(
        db, request, actor=email, action="auth.api_key.create", outcome="SUCCESS",
        entity_type="api_token", entity_id=key_row.id,
        detail={"name": key_row.name, "prefix": key_row.prefix, "scopes": key_row.scopes,
                "expires_at": key_row.expires_at.isoformat(), "kind": "personal", "via": "registration"},
        actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    login_link = f"{settings.frontend_url.rstrip('/')}/login" if settings.frontend_url else "the sign-in page"
    queue_email_notification(
        background_tasks, db, settings, user, "registration",
        subject="Welcome to MarketPulse AI - your API key",
        text=(
            f"Welcome{(' ' + user.display_name) if user.display_name else ''} to MarketPulse AI.\n"
            "Your account has been created. Your unique personal API key (valid 90 days) is:\n"
            f"{registration_token}\n"
            f"Scopes: read, app:read\n"
            f"Sign in at {login_link} and manage keys in Settings > Account & security.\n"
            "Store this key securely like a password; it is shown only once. "
            "If account activation is required, an administrator must activate you before signing in."
        ),
    )
    if not is_active:
        return JSONResponse(
            {"user": UserOut.model_validate(user).model_dump(mode="json"),
             "permissions": sorted(permissions_for_role(user.role)),
             "auth_method": "pending_activation",
             "message": "Account created; activation required by an administrator."},
            status_code=202,
        )
    issued = authenticate_user(db, settings, email=email, password=payload.password, request=request)
    user = db.get(User, user.id)
    out = JSONResponse(
        _session_out(user, issued, AuthContext(kind="user", scopes=frozenset(), auth_method="password")).model_dump(mode="json"),
        status_code=201,
    )
    _set_auth_cookies(out, issued, settings)
    return out


@router.post("/refresh", response_model=AuthSessionOut)
def refresh(request: Request, response: Response, db: DbSession, settings: SettingsDep,
            payload: RefreshRequest | None = Body(default=None)):
    token = request.cookies.get(REFRESH_COOKIE) if request is not None else None
    if not token and payload is not None:
        token = payload.refresh_token
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing refresh token")
    issued = rotate_refresh(db, settings, token, request=request)
    session_row = db.get(RefreshToken, issued.session_id)
    user = db.get(User, session_row.user_id)
    _set_auth_cookies(response, issued, settings)
    return _session_out(user, issued, AuthContext(kind="user", scopes=frozenset(), auth_method="refresh"))


@router.post("/logout")
def logout(request: Request, response: Response, db: DbSession, settings: SettingsDep):
    ctx: AuthContext | None = getattr(request.state, "principal", None)
    refreshed = False
    refresh_token = request.cookies.get(REFRESH_COOKIE)
    if refresh_token:
        session = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == digest_token(refresh_token)))
        if session is not None:
            refreshed = revoke_session(db, session.id, reason="logout", request=request, settings=settings)
    if not refreshed and ctx and ctx.session_id:
        revoke_session(db, ctx.session_id, reason="logout", request=request, settings=settings)
    elif not refreshed and ctx and ctx.user_id and ctx.kind in {"user"}:
        revoke_all_user_sessions(db, ctx.user_id, reason="logout", request=request, settings=settings)
    db.commit()
    _clear_auth_cookies(response, settings)
    return {"logged_out": True}


@router.get("/me")
def me(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    user = db.get(User, ctx.user_id) if ctx.user_id else None
    status = disclaimer_status(db, ctx)
    return {
        "user": UserOut.model_validate(user) if user else None,
        "permissions": sorted(ctx.permissions),
        "role": user.role if user else "OWNER",
        "session_id": ctx.session_id,
        "auth_method": ctx.auth_method,
        "actor": ctx.actor,
        "disclaimer_acknowledged": status["acknowledged"],
        "disclaimer_version": status["disclaimer_version"],
    }


@router.get("/disclaimer/status", response_model=DisclaimerStatusOut)
def get_disclaimer_status(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    return DisclaimerStatusOut(**disclaimer_status(db, ctx))


@router.post("/disclaimer/acknowledge", response_model=DisclaimerStatusOut)
def post_disclaimer_acknowledge(
    payload: DisclaimerAckRequest, request: Request, db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    acknowledge_disclaimer(db, settings, ctx, request=request)
    db.commit()
    return DisclaimerStatusOut(**disclaimer_status(db, ctx))


@router.patch("/me")
def update_me(payload: ProfileUpdate, request: Request, db: DbSession, settings: SettingsDep,
              ctx: AuthContext = Depends(require_api_key)):
    if not ctx.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Profile updates require a user account")
    user = db.get(User, ctx.user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    user.display_name = payload.display_name.strip()
    audit_request(
        db, request, actor=ctx.actor, action="auth.profile.update", outcome="SUCCESS",
        entity_type="user", entity_id=user.id, detail={"display_name": user.display_name},
        actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    return UserOut.model_validate(user)


@router.get("/email-notifications", response_model=EmailNotificationsOut)
def get_email_notifications(db: DbSession, settings: SettingsDep, ctx: AuthContext = Depends(require_api_key)):
    if not ctx.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Email notifications require a user account")
    prefs = get_email_notification_settings(db, ctx.user_id)
    return EmailNotificationsOut(**prefs, email_configured=smtp_configured(settings))


@router.put("/email-notifications", response_model=EmailNotificationsOut)
def update_email_notifications(
    payload: EmailNotificationsUpdate, request: Request, db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    if not ctx.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Email notifications require a user account")
    unknown = sorted(set(payload.events) - set(EMAIL_NOTIFICATION_EVENTS))
    if unknown:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown email notification events: {', '.join(unknown)}")
    prefs = set_email_notification_settings(
        db, ctx.user_id,
        events=payload.events or None,
        notifier_emails=[str(e) for e in payload.notifier_emails] if payload.notifier_emails is not None else None,
    )
    audit_request(
        db, request, actor=ctx.actor, action="auth.email_notifications.update", outcome="SUCCESS",
        entity_type="user", entity_id=ctx.user_id, detail=prefs,
        actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    return EmailNotificationsOut(**prefs, email_configured=smtp_configured(settings))


@router.post("/change-password")
def change_own_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    db: DbSession,
    settings: SettingsDep,
    background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(require_api_key),
):
    if not ctx.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Password change requires a user account")
    user = db.get(User, ctx.user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    change_password(db, settings, user, current_password=payload.current_password,
                    new_password=payload.new_password, request=request)
    queue_email_notification(
        background_tasks, db, settings, user, "password_changed",
        subject="MarketPulse AI password changed",
        text=f"Your MarketPulse AI password was changed at {utcnow().isoformat()} (UTC). All sessions were signed out. If this was not you, reset your password immediately.",
    )
    _clear_auth_cookies(response, settings)
    return {"changed": True, "sessions_revoked": True}


@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
def request_password_reset(payload: PasswordResetRequest, request: Request, db: DbSession, settings: SettingsDep, background_tasks: BackgroundTasks):
    # Identical response regardless of whether the account exists.
    message = {"detail": "If the account exists and recovery is enabled, a one-time reset token has been issued."}
    if settings.password_reset_enabled:
        user = db.scalar(select(User).where(User.email == str(payload.email).strip().lower()))
        if user is not None and user.is_active:
            token = create_reset_token(db, settings, user, requested_by="self-service", request=request)
            # Deliver out-of-band by email when SMTP is configured; failures
            # are logged inside the mailer and never change this response.
            background_tasks.add_task(send_password_reset_email, settings, to=user.email, token=token)
            # Notifiers (not the user, who already got the token) are alerted too.
            queue_email_notification(
                background_tasks, db, settings, user, "password_reset_requested",
                subject="MarketPulse AI password reset requested",
                text=f"A password reset was requested for account {user.email} at {utcnow().isoformat()} (UTC). A one-time token was emailed to the account owner.",
                include_user=False,
            )
        else:
            audit_request(
                db, request, actor="unknown", action="auth.password_reset.request", outcome="FAILURE",
                entity_type="user", detail={"reason": "unknown_or_inactive"},
                trust_proxy=settings.trust_proxy_headers,
            )
            db.commit()
    else:
        audit_request(
            db, request, actor="unknown", action="auth.password_reset.request", outcome="DENIED",
            entity_type="user", detail={"reason": "disabled"},
            trust_proxy=settings.trust_proxy_headers,
        )
        db.commit()
    return message


@router.post("/password-reset/confirm")
def confirm_password_reset(
    payload: PasswordResetConfirm, request: Request, response: Response, db: DbSession, settings: SettingsDep, background_tasks: BackgroundTasks
):
    if not settings.password_reset_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Password recovery is disabled")
    reset_row = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == digest_token(payload.token)))
    reset_user = db.get(User, reset_row.user_id) if reset_row is not None else None
    consume_reset_token(db, settings, payload.token, payload.new_password, request=request)
    if reset_user is not None:
        queue_email_notification(
            background_tasks, db, settings, reset_user, "password_reset_completed",
            subject="MarketPulse AI password reset completed",
            text=f"Your MarketPulse AI password was reset at {utcnow().isoformat()} (UTC) and all sessions were signed out. If this was not you, contact an administrator immediately.",
        )
    _clear_auth_cookies(response, settings)
    return {"reset": True}


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(request: Request, db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    if not ctx.user_id:
        return []
    rows = db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == ctx.user_id).order_by(RefreshToken.created_at.desc())
    ).all()
    return [
        SessionOut(
            id=row.id, created_at=row.created_at, expires_at=row.expires_at,
            ip_address=row.ip_address, user_agent=row.user_agent,
            revoked_at=row.revoked_at, used_at=row.used_at,
            is_current=row.id == ctx.session_id,
        )
        for row in rows
    ]


@router.delete("/sessions/{session_id}")
def revoke_own_session(session_id: str, request: Request, db: DbSession, settings: SettingsDep,
                       ctx: AuthContext = Depends(require_api_key)):
    if not ctx.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Session management requires a user account")
    session = db.get(RefreshToken, session_id)
    if session is None or session.user_id != ctx.user_id:
        raise HTTPException(status_code=404, detail="Session not found")
    ok = revoke_session(db, session_id, reason="user_revoked", request=request, settings=settings)
    db.commit()
    return {"revoked": ok}


@router.delete("/sessions")
def revoke_all_own_sessions(request: Request, response: Response, db: DbSession, settings: SettingsDep,
                            ctx: AuthContext = Depends(require_api_key)):
    if not ctx.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Session management requires a user account")
    count = revoke_all_user_sessions(db, ctx.user_id, reason="user_revoked_all", request=request, settings=settings)
    db.commit()
    _clear_auth_cookies(response, settings)
    return {"revoked": count}


# -- personal API keys --------------------------------------------------------


@router.get("/api-keys", response_model=list[PersonalKeyOut])
def list_personal_keys(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    if not ctx.user_id:
        return []
    rows = db.scalars(
        select(ApiToken).where(ApiToken.user_id == ctx.user_id, ApiToken.kind == "personal")
        .order_by(ApiToken.created_at.desc())
    ).all()
    return [PersonalKeyOut.model_validate(row) for row in rows]


@router.post("/api-keys", response_model=PersonalKeyCreated, status_code=status.HTTP_201_CREATED)
def create_personal_key(
    payload: PersonalKeyCreate, request: Request, db: DbSession, settings: SettingsDep, background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.API_KEYS_MANAGE)
    if not ctx.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="API keys require a user account")
    user = db.get(User, ctx.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    token = generate_token("mpk")
    row = ApiToken(
        id=new_uuid(),
        name=payload.name.strip(),
        token_hash=hash_token(token, settings),
        prefix=token[:12],
        kind="personal",
        user_id=user.id,
        scopes=list(dict.fromkeys(payload.scopes)),
        expires_at=utcnow() + timedelta(days=payload.expires_in_days),
    )
    db.add(row)
    audit_request(
        db, request, actor=ctx.actor, action="auth.api_key.create", outcome="SUCCESS",
        entity_type="api_token", entity_id=row.id,
        detail={"name": row.name, "prefix": row.prefix, "scopes": row.scopes,
                "expires_at": row.expires_at.isoformat(), "kind": "personal"},
        actor_user_id=user.id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    queue_email_notification(
        background_tasks, db, settings, user, "api_key_created",
        subject="MarketPulse AI API key created",
        text=(
            f"A new personal API key was created for your account ({user.email}).\n"
            f"Name: {row.name}\nKey: {token}\nScopes: {', '.join(row.scopes)}\n"
            f"Expires: {row.expires_at.isoformat() if row.expires_at else 'never'}\n"
            "Store it securely like a password. If you did not create this key, revoke it in Settings > Account & security."
        ),
    )
    return PersonalKeyCreated(**{**PersonalKeyOut.model_validate(row).model_dump(), "token": token})


@router.post("/api-keys/{key_id}/rotate", response_model=PersonalKeyCreated)
def rotate_personal_key(
    key_id: str, request: Request, db: DbSession, settings: SettingsDep, background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.API_KEYS_MANAGE)
    row = db.get(ApiToken, key_id)
    if row is None or row.user_id != ctx.user_id or row.kind != "personal":
        raise HTTPException(status_code=404, detail="API key not found")
    token = generate_token("mpk")
    new_row = ApiToken(
        id=new_uuid(),
        name=row.name,
        token_hash=hash_token(token, settings),
        prefix=token[:12],
        kind="personal",
        user_id=row.user_id,
        scopes=list(row.scopes or []),
        expires_at=utcnow() + timedelta(days=30),
        rotated_from_id=row.id,
    )
    db.add(new_row)
    row.revoked = True
    row.revoked_at = utcnow()
    row.revoked_reason = "rotated"
    audit_request(
        db, request, actor=ctx.actor, action="auth.api_key.rotate", outcome="SUCCESS",
        entity_type="api_token", entity_id=new_row.id,
        detail={"old_key_id": row.id, "prefix": new_row.prefix, "scopes": new_row.scopes},
        actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    owner = db.get(User, new_row.user_id)
    if owner is not None:
        queue_email_notification(
            background_tasks, db, settings, owner, "api_key_rotated",
            subject="MarketPulse AI API key rotated",
            text=(
                f"Your personal API key '{new_row.name}' was rotated; the previous key is now revoked.\n"
                f"New key: {token}\nScopes: {', '.join(new_row.scopes)}\n"
                f"Expires: {new_row.expires_at.isoformat() if new_row.expires_at else 'never'}\n"
                "Store it securely like a password. If you did not rotate this key, revoke it in Settings > Account & security."
            ),
        )
    return PersonalKeyCreated(**{**PersonalKeyOut.model_validate(new_row).model_dump(), "token": token})


@router.delete("/api-keys/{key_id}")
def revoke_personal_key(
    key_id: str, request: Request, db: DbSession, settings: SettingsDep, background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.API_KEYS_MANAGE)
    row = db.get(ApiToken, key_id)
    if row is None or row.user_id != ctx.user_id or row.kind != "personal":
        raise HTTPException(status_code=404, detail="API key not found")
    row.revoked = True
    row.revoked_at = utcnow()
    row.revoked_reason = "user_revoked"
    audit_request(
        db, request, actor=ctx.actor, action="auth.api_key.revoke", outcome="SUCCESS",
        entity_type="api_token", entity_id=row.id, detail={"prefix": row.prefix},
        actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    owner = db.get(User, row.user_id)
    if owner is not None:
        queue_email_notification(
            background_tasks, db, settings, owner, "api_key_revoked",
            subject="MarketPulse AI API key revoked",
            text=f"Your personal API key '{row.name}' (prefix {row.prefix}) was revoked at {utcnow().isoformat()} (UTC) and can no longer be used.",
        )
    return {"revoked": True}


# -- user administration -------------------------------------------------------


@router.get("/users", response_model=list[UserOut])
def list_users(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    require_permission(ctx, Permission.USERS_READ)
    rows = db.scalars(select(User).order_by(User.created_at)).all()
    return [UserOut.model_validate(row) for row in rows]


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def admin_create_user(
    payload: UserCreate, request: Request, db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.USERS_MANAGE)
    actor = db.get(User, ctx.user_id) if ctx.user_id else None
    actor_role = Role(actor.role) if actor else Role.OWNER
    target_role = Role(payload.role)
    if target_role == Role.SUPERADMIN and not (actor is not None and actor.is_platform_owner):
        raise HTTPException(status_code=403, detail="Only the platform owner can assign SUPERADMIN")
    if not can_manage_role(actor_role, target_role, actor_id=ctx.user_id):
        raise HTTPException(status_code=403, detail="Not permitted to assign that role")
    email = str(payload.email).strip().lower()
    if db.scalar(select(User).where(User.email == email)) is not None:
        raise HTTPException(status_code=409, detail="Email already registered")
    try:
        validate_password_strength(payload.password, settings)
    except PasswordPolicyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    user = User(
        id=new_uuid(), email=email, display_name=payload.display_name.strip(),
        password_hash=hash_password(payload.password, settings), role=target_role.value,
        is_active=True, is_verified=True, token_version=0, failed_login_count=0,
        password_changed_at=utcnow(),
    )
    db.add(user)
    audit_request(
        db, request, actor=ctx.actor, action="auth.user.create", outcome="SUCCESS",
        entity_type="user", entity_id=user.id,
        detail={"email": email, "role": user.role}, actor_user_id=ctx.user_id,
        trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    return UserOut.model_validate(user)


@router.patch("/users/{user_id}", response_model=UserOut)
def admin_update_user(
    user_id: str, payload: UserUpdate, request: Request, db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    require_permission(ctx, Permission.USERS_MANAGE)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    actor = db.get(User, ctx.user_id) if ctx.user_id else None
    actor_role = Role(actor.role) if actor else Role.OWNER
    if user.role == Role.OWNER.value and actor_role not in (Role.OWNER, Role.SUPERADMIN):
        raise HTTPException(status_code=403, detail="Owner account cannot be modified by non-owners")
    changes = payload.model_dump(exclude_unset=True)
    # Platform-owner protection: the designated owner account can never be
    # demoted or deactivated through the API (bootstrap/CLI only).
    if getattr(user, "is_platform_owner", False):
        if ("role" in changes and changes["role"] is not None and changes["role"] != user.role) or changes.get("is_active") is False:
            raise HTTPException(status_code=400, detail="The platform owner account is permanent and cannot be demoted or deactivated")
    if "role" in changes and changes["role"] is not None:
        target_role = Role(changes["role"])
        if target_role == Role.SUPERADMIN and not (actor is not None and actor.is_platform_owner):
            raise HTTPException(status_code=403, detail="Only the platform owner can assign SUPERADMIN")
        if not can_manage_role(actor_role, target_role, actor_id=ctx.user_id, target_id=user.id):
            raise HTTPException(status_code=403, detail="Not permitted to assign that role")
        old_role = user.role
        user.role = target_role.value
        user.token_version += 1
        audit_request(
            db, request, actor=ctx.actor, action="auth.user.role_change", outcome="SUCCESS",
            entity_type="user", entity_id=user.id,
            detail={"from": old_role, "to": user.role}, actor_user_id=ctx.user_id,
            trust_proxy=settings.trust_proxy_headers,
        )
    if "is_active" in changes and changes["is_active"] is not None:
        if user.id == ctx.user_id and not changes["is_active"]:
            raise HTTPException(status_code=400, detail="Cannot deactivate your own account")
        if changes["is_active"] != user.is_active:
            user.is_active = changes["is_active"]
            user.deactivated_at = None if user.is_active else utcnow()
            user.token_version += 1
            audit_request(
                db, request, actor=ctx.actor,
                action="auth.user.activate" if user.is_active else "auth.user.deactivate",
                outcome="SUCCESS", entity_type="user", entity_id=user.id,
                detail={"is_active": user.is_active}, actor_user_id=ctx.user_id,
                trust_proxy=settings.trust_proxy_headers,
            )
    if "display_name" in changes and changes["display_name"] is not None:
        user.display_name = changes["display_name"].strip()
    if "role" in changes or "is_active" in changes:
        revoke_all_user_sessions(db, user.id, reason="account_privilege_change", request=request, settings=settings)
    db.commit()
    return UserOut.model_validate(user)


@router.post("/users/{user_id}/reset-token")
def admin_issue_reset_token(
    user_id: str, request: Request, db: DbSession, settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    """Offline recovery: OWNER/ADMIN gets a single-display reset token to deliver out-of-band."""
    require_permission(ctx, Permission.USERS_MANAGE)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    actor = db.get(User, ctx.user_id) if ctx.user_id else None
    actor_role = Role(actor.role) if actor else Role.OWNER
    if user.role in (Role.OWNER.value, Role.SUPERADMIN.value) and actor_role not in (Role.OWNER, Role.SUPERADMIN):
        raise HTTPException(status_code=403, detail="Owner account cannot be recovered by non-owners")
    token = create_reset_token(db, settings, user, requested_by=ctx.actor, request=request)
    return {
        "user_id": user.id,
        "reset_token": token,
        "expires_in_minutes": 30,
        "note": "Shown once. Deliver out-of-band; the server stores only a hash.",
    }


# Re-export for tests/CLI that need bootstrap owner creation.
__all__ = ["router", "ensure_bootstrap_owner", "API_KEY_SCOPES"]
