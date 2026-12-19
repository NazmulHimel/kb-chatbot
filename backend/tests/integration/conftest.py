"""Fixtures backed by real SQLite files in a temp folder."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kbbot.infrastructure.db.engine import create_engine, create_session_factory
from kbbot.infrastructure.vector.sqlite_vec_store import SqliteVecStore
from tests.helpers import migrate

pytestmark = pytest.mark.integration


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """An application database migrated to the latest revision."""
    path = tmp_path / "app.db"
    migrate(f"sqlite+aiosqlite:///{path.as_posix()}")
    return path


@pytest.fixture
async def sessions(db_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    yield create_session_factory(engine)
    await engine.dispose()


@pytest.fixture
async def vector_store(tmp_path: Path) -> AsyncIterator[SqliteVecStore]:
    store = SqliteVecStore(tmp_path / "vectors.db", dim=4)
    await store.initialize()
    yield store
    await store.close()
