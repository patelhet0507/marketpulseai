"""Database engine, connection pooling and session factory.

Production PostgreSQL uses bounded pooling with pre-ping, connection/statement
timeouts and recycle. SQLite retains dev/test compatibility. The engine never
creates, deletes or recreates tables; schema changes run only via Alembic.
"""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, text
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

    connect_args: dict[str, object] = {"connect_timeout": settings.db_connect_timeout}
    if settings.db_statement_timeout_ms:
        # PostgreSQL accepts statement_timeout via startup options.
        connect_args["options"] = f"-c statement_timeout={settings.db_statement_timeout_ms}"
    return create_engine(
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
