"""Database engine, session management, and initialization helpers."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from app.config import get_settings
from app.core.logging_config import get_logger

logger = get_logger(__name__)

Base = declarative_base()

_engine: Engine | None = None
_SessionLocal: sessionmaker | None = None


def get_engine() -> Engine:
    """Create (or return) the global SQLAlchemy engine."""
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_engine(
            settings.database_url,
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=5,
            max_overflow=10,
            future=True,
        )
    return _engine


def get_session_factory() -> sessionmaker:
    """Return a configured session factory."""
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(
            bind=get_engine(),
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
    return _SessionLocal


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that yields a database session."""
    session_factory = get_session_factory()
    db = session_factory()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """Context manager for transactional operations outside request scope."""
    session_factory = get_session_factory()
    db = session_factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def ensure_database_exists() -> None:
    """Create the MySQL database if it does not exist."""
    settings = get_settings()
    server_engine = create_engine(
        settings.server_url,
        pool_pre_ping=True,
        future=True,
        isolation_level="AUTOCOMMIT",
    )
    db_name = settings.db_name
    # Validate db_name is a simple identifier to avoid injection in DDL
    if not db_name.replace("_", "").isalnum():
        raise ValueError("Invalid database name. Use only letters, numbers, and underscores.")
    try:
        with server_engine.connect() as conn:
            conn.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            )
        logger.info("Database '%s' is ready.", db_name)
    finally:
        server_engine.dispose()


def init_db() -> None:
    """Ensure database exists and create tables."""
    ensure_database_exists()
    # Import models so they are registered on Base.metadata
    from app.database import models  # noqa: F401

    Base.metadata.create_all(bind=get_engine())
    logger.info("Database tables are ready.")


def check_db_connection() -> tuple[bool, str]:
    """Check database connectivity for health reporting."""
    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, "connected"
    except SQLAlchemyError as exc:
        logger.warning("Database health check failed: %s", exc.__class__.__name__)
        return False, "disconnected"
    except Exception as exc:
        logger.warning("Database health check error: %s", exc.__class__.__name__)
        return False, "disconnected"


def reset_engine() -> None:
    """Dispose and reset the global engine/session factory (useful for tests)."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None
