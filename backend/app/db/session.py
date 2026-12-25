"""Database engine, connection pooling and session factory.

Production PostgreSQL uses bounded pooling with pre-ping, connection/statement
timeouts and recycle. SQLite retains dev/test compatibility. The engine never
creates, deletes or recreates tables; schema changes run only via Alembic.
"""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event, text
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
    # unsupported startup parameters, which breaks every connection.
    # Apply them with SET on connect instead (best-effort, never fatal).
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

    Best-effort only: pooled endpoints in transaction mode may refuse SET,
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
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_database_connection() -> tuple[bool, str]:
    """Read-only connectivity check; never mutates or creates schema."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True, "ok"
    except Exception as exc:
        return False, f"error: {type(exc).__name__}"
