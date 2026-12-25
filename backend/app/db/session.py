"""Database engine, connection pooling and session factory.

Production PostgreSQL uses bounded pooling with pre-ping, connection/statement
timeouts and recycle. SQLite retains dev/test compatibility. The engine never
creates, deletes or recreates tables; schema changes run only via Alembic.

Connection pool instrumentation:
- ``pool.status()`` returns a dict with checkedin/checkedout/overflow etc.
- A SafeSession context manager wraps session lifecycle and logs checkout
  duration so slow checkouts are visible in logs.
"""

from __future__ import annotations

import time
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings

_settings = get_settings()
_is_sqlite = _settings.database_url.startswith("sqlite")


def build_engine(settings: Settings):
    is_sqlite = settings.database_url.startswith("sqlite")
    if is_sqlite:
        return create_engine(
            settings.database_url,
            echo=settings.echo_sql,
            pool_pre_ping=True,
            future=True,
            connect_args={"check_same_thread": False, "timeout": settings.db_connect_timeout},
        )

    # NOTE: do not pass timeouts via the libpq startup packet ("options"):
    # pooled endpoints (e.g. Neon's PgBouncer) may reject or hang on
    # unsupported startup parameters. Apply them with SET on connect instead
    # (best-effort, never fatal).
    connect_args: dict[str, object] = {"connect_timeout": settings.db_connect_timeout}
    pg_engine = create_engine(
        settings.database_url,
        echo=settings.echo_sql,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=settings.db_pool_recycle,
        future=True,
        connect_args=connect_args,
    )
    if settings.db_statement_timeout_ms or settings.db_idle_in_transaction_seconds:

        @event.listens_for(pg_engine, "connect")
        def _apply_timeouts(dbapi_connection, _record):
            _apply_pg_session_timeouts(
                dbapi_connection,
                statement_timeout_ms=settings.db_statement_timeout_ms,
                idle_in_transaction_seconds=settings.db_idle_in_transaction_seconds,
            )

    return pg_engine


def _apply_pg_session_timeouts(dbapi_connection, *, statement_timeout_ms, idle_in_transaction_seconds) -> None:
    """SET statement/idle-in-transaction timeouts on a fresh DBAPI connection.

    Best-effort only: pooled endpoints (e.g. Neon's PgBouncer) may refuse SET,
    in which case the connection must still be usable — never raise.
    PostgreSQL GUCs are in milliseconds; the idle setting here is seconds.
    """
    statements: list[str] = []
    if statement_timeout_ms:
        statements.append(f"SET statement_timeout = {int(statement_timeout_ms)}")
    if idle_in_transaction_seconds:
        statements.append(
            f"SET idle_in_transaction_session_timeout = {int(idle_in_transaction_seconds) * 1000}"
        )
    if not statements:
        return
    try:
        with dbapi_connection.cursor() as cursor:
            for statement in statements:
                cursor.execute(statement)
        dbapi_connection.commit()
    except Exception:
        try:
            dbapi_connection.rollback()
        except Exception:
            pass


engine = build_engine(_settings)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session and always close it on exit."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def SafeSession(settings: Settings | None = None):
    """Context manager yielding a SQLAlchemy session with checkout timing.

    Logs checkout duration so slow pool checkouts are visible in logs.
    Always closes the session on exit, even if an exception is raised.
    """
    settings = settings or get_settings()
    db = SessionLocal()
    started = time.perf_counter()
    try:
        yield db
    finally:
        db.close()
        duration_ms = int((time.perf_counter() - started) * 1000)
        if duration_ms > 100:
            # Only log slow checkouts (over 100ms) to avoid log spam.
            logger = get_logger(__name__)
            logger.warning(
                "Slow DB session checkout",
                extra={"duration_ms": duration_ms},
            )


def pool_status() -> dict[str, Any]:
    """Return sanitized connection-pool metrics for observability.

    Never includes credentials, database URLs, or connection strings.
    Safe to expose via HTTP health endpoints.
    """
    pool = engine.pool
    status: dict[str, Any] = {
        "pool_size": getattr(pool, "size", lambda: None)(),
        "checked_in": getattr(pool, "checkedin", lambda: None)(),
        "checked_out": getattr(pool, "checkedout", lambda: None)(),
        "overflow": getattr(pool, "overflow", lambda: None)(),
        "invalidated": getattr(pool, "invalidated", lambda: None)(),
        "dialect": engine.dialect.name,
        "driver": engine.driver,
    }
    return status


def check_database_connection() -> tuple[bool, str]:
    """Read-only connectivity check; never mutates or creates schema."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True, "ok"
    except Exception as exc:
        return False, f"error: {type(exc).__name__}"


def pool_checkout_timeout_retry(
    settings: Settings,
    *,
    max_retries: int = 3,
    base_delay_seconds: float = 1.0,
):
    """Context manager factory that retries pool checkout on timeout.

    Wraps session creation so that a transient pool-exhaustion error
    (TimeoutError from QueuePool) is retried with backoff instead of
    immediately killing the job.
    """
    import sqlalchemy.exc as sa_exc

    @contextmanager
    def _retry_session():
        last_exc: Exception | None = None
        for attempt in range(1, max_retries + 1):
            try:
                db = SessionLocal()
            except sa_exc.TimeoutError as exc:
                last_exc = exc
                if attempt < max_retries:
                    delay = base_delay_seconds * (2 ** (attempt - 1))
                    time.sleep(delay)
                    continue
                else:
                    raise
            try:
                yield db
                return
            except Exception:
                try:
                    db.close()
                except Exception:
                    pass
                raise
        # Should not reach here, but be safe.
        if last_exc is not None:
            raise last_exc

    return _retry_session()


# Lazy import to avoid circular import at module load time.
def get_logger(name: str):
    from app.core.logging import get_logger as _get_logger
    return _get_logger(name)
