from pathlib import Path

from sqlalchemy import text

from kbbot.core.container import ALEMBIC_DIR
from kbbot.infrastructure.db.engine import create_engine
from kbbot.infrastructure.db.migrations import current_revision, head_revision


async def test_file_database_uses_wal(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite+aiosqlite:///{(tmp_path / 'app.db').as_posix()}")
    async with engine.connect() as conn:
        mode = (await conn.execute(text("PRAGMA journal_mode"))).scalar_one()
    await engine.dispose()
    assert mode == "wal"


async def test_memory_database_keeps_default_journal() -> None:
    engine = create_engine("sqlite+aiosqlite:///:memory:")
    async with engine.connect() as conn:
        mode = (await conn.execute(text("PRAGMA journal_mode"))).scalar_one()
    await engine.dispose()
    assert mode == "memory"


def test_head_revision_reads_versions_folder(tmp_path: Path) -> None:
    assert head_revision(ALEMBIC_DIR) == "0009"
    assert head_revision(tmp_path) is None


async def test_current_revision_of_unmigrated_database(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite+aiosqlite:///{(tmp_path / 'app.db').as_posix()}")
    assert await current_revision(engine) is None
    await engine.dispose()


async def test_current_revision_of_migrated_database(db_path: Path) -> None:
    engine = create_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    assert await current_revision(engine) == head_revision(ALEMBIC_DIR)
    await engine.dispose()
