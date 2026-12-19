from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from kbbot.infrastructure.db.models import Base
from tests.integration.conftest import alembic_config

TABLES = {
    "tenants",
    "sources",
    "documents",
    "chunks",
    "conversations",
    "messages",
    "feedback",
    "verified_answers",
    "sql_examples",
    "ingestion_jobs",
}


def test_migration_matches_models(db_path: Path) -> None:
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    with engine.connect() as conn:
        assert set(inspect(conn).get_table_names()) >= TABLES
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == []


def test_every_table_has_tenant_and_timestamps() -> None:
    for name in TABLES:
        columns = set(Base.metadata.tables[name].columns.keys())
        assert {"created_at", "updated_at"} <= columns
        assert "tenant_id" in columns or name == "tenants"


def test_downgrade_removes_tables(db_path: Path) -> None:
    command.downgrade(alembic_config(f"sqlite+aiosqlite:///{db_path.as_posix()}"), "base")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    with engine.connect() as conn:
        assert not TABLES & set(inspect(conn).get_table_names())
    engine.dispose()
