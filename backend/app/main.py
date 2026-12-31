"""FastAPI application entry point."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from sqlalchemy import inspect

from app import __version__
from app.api.router import api_router
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import SecurityMiddleware, RenderHostValidationMiddleware
from app.core.rate_limit import make_rate_limit_middleware
from app.db.session import SessionLocal, engine
from app.workers.scheduler import start_scheduler, stop_scheduler

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging()
    if settings.is_production:
        from app.core.env_validation import enforce_environment

        enforce_environment(settings)
    if settings.enable_sec_edgar:
        from app.services.provider_config import validate_sec_user_agent

        sec_ok, sec_reason = validate_sec_user_agent(settings.sec_user_agent)
        if not sec_ok:
            logger.warning("SEC EDGAR is enabled but not configured: %s", sec_reason)
    try:
        tables = set(inspect(engine).get_table_names())
        required = {"sources", "users", "alembic_version"}
        missing = required - tables
        if missing:
            message = (
                "Database schema is missing required tables (%s). Run 'alembic upgrade head' before starting."
                % ", ".join(sorted(missing))
            )
            if settings.is_production:
                raise RuntimeError(message)
            logger.warning(message)
        elif settings.auth_required:
            from app.services.auth import ensure_bootstrap_owner

            with SessionLocal() as session:
                ensure_bootstrap_owner(session)
                session.commit()
        # Idempotent platform-owner bootstrap: when PLATFORM_OWNER_EMAIL is
        # set, the EXISTING account with that email is promoted (role
        # SUPERADMIN + is_platform_owner) on every boot. Never creates a
        # user; no-op when unset or the account does not exist yet.
        if settings.platform_owner_email and not missing:
            from app.services.auth import promote_platform_owner

            with SessionLocal() as session:
                promoted = promote_platform_owner(session, settings.platform_owner_email)
                session.commit()
                if promoted is not None:
                    logger.info("Platform owner bootstrap: %s is SUPERADMIN", promoted.email)
    except RuntimeError:
        raise
    except Exception as exc:  # pragma: no cover - runtime dependent
        if settings.is_production:
            raise RuntimeError("Cannot verify production database schema") from exc
        logger.warning("Could not inspect database schema: %s", exc)

    if settings.is_production and not settings.auth_secret_key:
        logger.error("AUTH_SECRET_KEY is required in production; authentication will fail closed")
    elif not settings.auth_secret_key:
        logger.warning("AUTH_SECRET_KEY not set: using a per-process ephemeral key (development only)")
    if settings.is_production and not settings.auth_cookie_secure_effective:
        logger.warning("AUTH_COOKIE_SECURE=false in production: cookies will not have the Secure attribute")
    if settings.rate_limit_enabled:
        service = getattr(app.state, "rate_limit_service", None)
        if service is not None:
            logger.info("Rate limiting active (backend=%s)", service.backend)

    if settings.scheduler_enabled:
        start_scheduler(settings)
    yield
    stop_scheduler()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "Personal stock-market intelligence and AI research platform. "
            "No automated trading. Predictions are uncalibrated research outputs unless "
            "a calibration artifact is registered."
        ),
        lifespan=lifespan,
    )

    # Render host validation must be the outermost middleware so it runs first:
    # if the Host header matches a Render project pattern, allow through;
    # otherwise, pass through to TrustedHostMiddleware for normal validation.
    app.add_middleware(
        RenderHostValidationMiddleware,
        trusted_host_list=settings.trusted_host_list,
    )

    # Registered first so subsequent middleware wrap it (outermost).
    if settings.rate_limit_enabled:
        rate_middleware = make_rate_limit_middleware(settings)
        app.middleware("http")(rate_middleware)
        app.state.rate_limit_service = rate_middleware.rate_service

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        # This project's Vercel production alias + preview deployments.
        allow_origin_regex=r"https://marketpulseai[\w-]*\.vercel\.app",
        allow_credentials=settings.cookie_auth_enabled,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-CSRF-Token", "X-Correlation-ID"],
        expose_headers=["X-Correlation-ID", "X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset", "X-RateLimit-Backend"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_host_list)
    app.add_middleware(SecurityMiddleware, settings=settings)

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.api_prefix)

    def _root_payload() -> dict:
        return {
            "app": settings.app_name,
            "version": __version__,
            "docs": "/docs",
            "api": settings.api_prefix,
            "no_automated_trading": True,
            "security": {
                "auth_required": settings.auth_required,
                "registration_enabled": settings.registration_enabled,
                "rate_limit_backend": getattr(app.state, "rate_limit_service", None).backend
                if getattr(app.state, "rate_limit_service", None) else "disabled",
            },
        }

    # GET+HEAD on "/" and on the API base itself: uptime monitors commonly
    # probe with HEAD (and bare /api), which must not 405/404.
    @app.api_route("/", methods=["GET", "HEAD"], tags=["meta"])
    def root():
        return _root_payload()

    @app.api_route(settings.api_prefix, methods=["GET", "HEAD"], tags=["meta"])
    def api_root():
        return _root_payload()

    @app.api_route(settings.api_prefix + "/", methods=["GET", "HEAD"], tags=["meta"], include_in_schema=False)
    def api_root_slash():
        return _root_payload()

    return app


app = create_app()
