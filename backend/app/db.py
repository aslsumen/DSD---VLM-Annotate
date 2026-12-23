"""Database engine/session setup.

SQLite is the default for local development and the acceptance demo.  The same
models and migrations run on PostgreSQL by pointing ``VLM_DATABASE_URL`` at a
PostgreSQL DSN (see docs/INSTALLATION_MANUAL.md).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings

SQLITE_BUSY_TIMEOUT_SECONDS = 30


def _create_engine(url: str) -> Engine:
    # Bound parameters can include rendered email bodies with single-use links.
    kwargs: dict[str, object] = {"pool_pre_ping": True, "future": True, "hide_parameters": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": SQLITE_BUSY_TIMEOUT_SECONDS}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _record):  # type: ignore[no-untyped-def]
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

    return engine


_settings = get_settings()
engine: Engine = _create_engine(_settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def reserve_sqlite_writer(session: Session) -> None:
    """Serialize read-modify-write operations where SQLite ignores FOR UPDATE."""
    connection = session.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


@contextmanager
def bounded_lock_wait(session: Session, seconds: float) -> Iterator[None]:
    """Fail after ``seconds`` instead of the usual wait when another writer holds a lock.

    Check the error with :func:`is_lock_timeout`, and roll back before using the
    session again. On PostgreSQL the limit lasts until the end of the transaction.
    """
    connection = session.connection()
    milliseconds = max(1, int(seconds * 1000))
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql(f"PRAGMA busy_timeout = {milliseconds}")
        try:
            yield
        finally:
            # The setting belongs to the pooled connection, not to the transaction.
            connection.exec_driver_sql(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_SECONDS * 1000}")
    else:
        if connection.dialect.name == "postgresql":
            connection.exec_driver_sql(f"SET LOCAL lock_timeout = {milliseconds}")
        yield


def is_lock_timeout(exc: DBAPIError) -> bool:
    """Whether a lock was not obtained in time; any other database error is a real failure."""
    sqlite_code = getattr(exc.orig, "sqlite_errorcode", None)
    if sqlite_code is not None:
        return sqlite_code & 0xFF == sqlite3.SQLITE_BUSY  # the low byte is the primary code
    state = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
    return state == "55P03"  # lock_not_available


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a request-scoped session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for scripts/worker/tests."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def configure_database(url: str) -> None:
    """Re-bind the module-level engine/session factory (used by tests)."""
    global engine, SessionLocal
    engine = _create_engine(url)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
