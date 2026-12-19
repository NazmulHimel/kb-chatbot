"""Async SQLAlchemy engine helpers for SQLite databases."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def _plain_sqlite_file(url: str) -> str | None:
    """Path of a writable, file-based SQLite URL; None for memory, URI or other databases."""
    parsed = make_url(url)
    if not parsed.drivername.startswith("sqlite") or not parsed.database:
        return None
    database = parsed.database
    if database == ":memory:" or database.startswith("file:"):
        return None
    return database


def ensure_sqlite_parent_dir(url: str) -> None:
    """Create the folder of a file-based SQLite URL so the first connect does not fail."""
    database = _plain_sqlite_file(url)
    if database is not None:
        Path(database).parent.mkdir(parents=True, exist_ok=True)


def _pragmas(*, wal: bool) -> Callable[[Any, Any], None]:
    def apply(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        if wal:
            # Readers (chat) keep working while background ingestion writes.
            cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    return apply


def create_engine(url: str, *, echo: bool = False) -> AsyncEngine:
    """Create an async engine.

    SQLite gets its folder created and foreign keys enabled; writable file databases also use
    WAL journal mode so reads are not blocked by a writer.
    """
    ensure_sqlite_parent_dir(url)
    engine = create_async_engine(url, echo=echo)
    if engine.dialect.name == "sqlite":
        wal = _plain_sqlite_file(url) is not None
        event.listen(engine.sync_engine, "connect", _pragmas(wal=wal))
    return engine


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Session factory used by the repositories."""
    return async_sessionmaker(engine, expire_on_commit=False)


async def ping(engine: AsyncEngine) -> bool:
    """Return True when the database answers ``SELECT 1``."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        return False
    return True
