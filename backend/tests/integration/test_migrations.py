from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import MetaData, create_engine, inspect, select

from kbbot.infrastructure.db.models import Base
from tests.helpers import alembic_config, migrate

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
    "users",
    "refresh_tokens",
    "widget_keys",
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


def test_feedback_survives_the_knowledge_id_migration(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    migrate(f"sqlite+aiosqlite:///{path.as_posix()}", "0003")
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    old = MetaData()
    old.reflect(engine)
    assert "knowledge_id" not in old.tables["feedback"].columns
    now = datetime(2026, 12, 21, tzinfo=UTC)
    common = {"tenant_id": "t", "created_at": now, "updated_at": now}
    message = {"conversation_id": "c", "role": "assistant", "content": "x"}
    with engine.begin() as conn:
        for table, row in (
            ("tenants", {"id": "t", "name": "T"}),
            ("conversations", {"id": "c"}),
            ("messages", {"id": "m", "citations": [], "metadata": {}, **message}),
            ("feedback", {"id": "f", "message_id": "m", "rating": "up"}),
        ):
            columns = old.tables[table].columns.keys()
            values = {k: v for k, v in (common | row).items() if k in columns}
            conn.execute(old.tables[table].insert().values(values))
    migrate(f"sqlite+aiosqlite:///{path.as_posix()}")
    with engine.connect() as conn:
        feedback = Base.metadata.tables["feedback"].columns
        rows = conn.execute(select(feedback.id, feedback.rating, feedback.knowledge_id)).all()
    engine.dispose()
    assert [tuple(r) for r in rows] == [("f", "up", None)]


def test_the_message_indexes_can_go_back_and_forth(db_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")

    def names() -> set[str | None]:
        return {i["name"] for i in inspect(engine).get_indexes("messages")}

    new = {"ix_messages_tenant_conversation_created", "ix_messages_tenant_created"}
    assert names() == new
    command.downgrade(alembic_config(url), "0008")
    assert names() == {"ix_messages_tenant_conversation"}
    migrate(url)
    assert names() == new
    engine.dispose()
