"""Text-to-SQL end to end on a seeded two-tenant shop, with a scripted model.

Real pieces: the shop database adapter, the validator, the schema catalog and the example
loader. The model is scripted, so the test checks the plumbing: the right context reaches
the prompt, a real SQLite error drives the repair, and each tenant gets its own rows.
"""

import json
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from kbbot.application.sql.check import CheckSQL
from kbbot.application.sql.examples import ImportSqlExamples
from kbbot.application.sql.generate_sql import GenerateSQL
from kbbot.application.sql.schema_catalog import IndexSchema, SchemaCatalog
from kbbot.application.sql.validator import SQLValidator
from kbbot.core.errors import UnsafeSQL, ValidationFailed
from kbbot.infrastructure.shop.examples import SHOP_EXAMPLES
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from kbbot.infrastructure.shop.sqlite_shop_db import SqliteShopDatabase
from tests.fakes import (
    FakeEmbedder,
    FakeLLM,
    FixedClock,
    InMemoryKnowledgeRepository,
    InMemorySchemaAnnotationRepository,
    InMemoryVectorStore,
)

TODAY = date(2026, 12, 20)
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
VOLUMES = {"demo": Volumes(60, 40, 400), "acme": Volumes(30, 25, 150)}
DELIVERED = "SELECT COUNT(*) AS delivered FROM orders WHERE status = 'delivered'"


def answer(sql: str) -> str:
    return json.dumps({"sql": sql, "tables": ["orders"], "reasoning": "Counts orders."})


class Setup:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.shop = SqliteShopDatabase(path)
        self.embedder = FakeEmbedder(dimension=64)
        self.vectors = InMemoryVectorStore()
        self.knowledge = InMemoryKnowledgeRepository()
        self.catalog = SchemaCatalog(
            shop=self.shop, annotations=InMemorySchemaAnnotationRepository()
        )

    async def prepare(self, tenant: str) -> None:
        index = IndexSchema(catalog=self.catalog, embedder=self.embedder, vectors=self.vectors)
        await index.execute(tenant)
        await ImportSqlExamples(
            knowledge=self.knowledge, embedder=self.embedder, vectors=self.vectors
        ).execute(tenant, seeds=SHOP_EXAMPLES)

    def generate(self, llm: FakeLLM) -> GenerateSQL:
        return GenerateSQL(
            llm=llm,
            embedder=self.embedder,
            vectors=self.vectors,
            knowledge=self.knowledge,
            catalog=self.catalog,
            validator=SQLValidator(row_limit=200, timezone=ZoneInfo("Asia/Dhaka")),
            shop=self.shop,
            clock=FixedClock(NOW),
        )

    def count(self, tenant: str) -> int:
        with sqlite3.connect(self.path) as connection:
            (n,) = connection.execute(
                "SELECT COUNT(*) FROM orders WHERE status = 'delivered' AND tenant_id = ?",
                (tenant,),
            ).fetchone()
        return int(n)


@pytest.fixture(scope="module")
def shop_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("shop") / "shop.db"
    seed_shop_database(path, tenants=VOLUMES, today=TODAY)
    return path


@pytest.fixture
async def setup(shop_path: Path) -> Setup:
    s = Setup(shop_path)
    for tenant in VOLUMES:
        await s.prepare(tenant)
    return s


@pytest.mark.parametrize("tenant", sorted(VOLUMES))
async def test_a_database_error_is_repaired_and_each_tenant_gets_its_rows(
    setup: Setup, tenant: str
) -> None:
    llm = FakeLLM(
        [answer("SELECT COUNT(*) FROM orders WHERE state = 'delivered'"), answer(DELIVERED)]
    )
    result = await setup.generate(llm).execute(tenant, "How many orders were delivered?")

    assert result.attempts == 2
    assert "no such column: state" in llm.calls[1][-1].content
    assert result.result.columns == ("delivered",)
    assert result.result.rows == ((setup.count(tenant),),)
    assert setup.count("demo") != setup.count("acme")


async def test_the_prompt_gets_the_shop_cards_and_hand_written_examples(setup: Setup) -> None:
    llm = FakeLLM([answer(DELIVERED)])
    result = await setup.generate(llm).execute("demo", "How many orders were delivered last month?")

    prompt = llm.calls[0][0].content
    assert "orders" in result.context.tables
    assert "Table: orders" in prompt
    assert "tenant_id" not in prompt
    assert result.context.examples, "the hand-written examples should be found"
    shipped = {e.sql for e in SHOP_EXAMPLES}
    assert {e.sql for e in result.context.examples} <= shipped
    assert "Sunday 2026-12-20" in prompt


async def test_refused_twice_then_the_error_is_raised(setup: Setup) -> None:
    llm = FakeLLM([answer("SELECT * FROM sqlite_master")] * 3)
    with pytest.raises(UnsafeSQL, match="Unknown table"):
        await setup.generate(llm).execute("demo", "Show me the schema")
    assert len(llm.calls) == 3


async def test_personal_columns_are_named_and_cannot_be_read(setup: Setup) -> None:
    sneaky = "SELECT COUNT(*) AS delivered FROM customers WHERE email LIKE '%@gmail.com'"
    llm = FakeLLM([answer(sneaky), answer(DELIVERED)])
    result = await setup.generate(llm).execute("demo", "How many customers use gmail?")

    assert "customers.email" in result.context.private_columns
    assert "customers.email" in llm.calls[0][0].content
    assert result.attempts == 2
    assert "no such column: email" in llm.calls[1][-1].content
    assert result.result.rows == ((setup.count("demo"),),)


async def test_a_checked_query_cannot_read_personal_columns(setup: Setup) -> None:
    check = CheckSQL(
        validator=SQLValidator(row_limit=200, timezone=ZoneInfo("Asia/Dhaka")),
        catalog=setup.catalog,
        shop=setup.shop,
        clock=FixedClock(NOW),
    )
    await check.execute("demo", "SELECT city, COUNT(*) FROM customers GROUP BY city")
    with pytest.raises(ValidationFailed, match="no such column: phone"):
        await check.execute("demo", "SELECT city FROM customers WHERE phone IS NOT NULL")
