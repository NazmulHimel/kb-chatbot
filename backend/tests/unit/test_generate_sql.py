import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from kbbot.application.sql.examples import GretelExample, gretel_record, sql_example_record
from kbbot.application.sql.generate_sql import GenerateSQL
from kbbot.application.sql.schema_catalog import IndexSchema, SchemaCatalog
from kbbot.application.sql.validator import SQLValidator
from kbbot.core.errors import SQLExecutionFailed, SQLNotAnswerable, UnsafeSQL, ValidationFailed
from kbbot.domain.models import (
    ColumnSchema,
    KnowledgeKind,
    LLMMessage,
    ReviewStatus,
    SQLExample,
    SQLResult,
    TableSchema,
    VectorRecord,
    freeze,
)
from tests.fakes import (
    FakeEmbedder,
    FakeLLM,
    FakeShopDatabase,
    FixedClock,
    InMemoryKnowledgeRepository,
    InMemorySchemaAnnotationRepository,
    InMemoryVectorStore,
)

TENANT = "demo"
NOW = datetime(2026, 11, 30, 20, 30, tzinfo=UTC)  # 02:30 on 1 December in Dhaka


def _col(name: str, type_: str = "TEXT", **kwargs: Any) -> ColumnSchema:
    return ColumnSchema(name=name, type=type_, **kwargs)


TABLES = [
    TableSchema(
        name="customers",
        columns=(
            _col("id", "INTEGER", primary_key=True),
            _col("tenant_id"),
            _col("name"),
            _col("email"),
            _col("city", description="customer's city"),
        ),
    ),
    TableSchema(
        name="orders",
        columns=(
            _col("id", "INTEGER", primary_key=True),
            _col("tenant_id"),
            _col("customer_id", "INTEGER", references="customers.id"),
            _col("status", description="pending|delivered|cancelled"),
            _col("order_date"),
            _col("total", "REAL"),
        ),
    ),
    TableSchema(
        name="products",
        columns=(
            _col("id", "INTEGER", primary_key=True),
            _col("tenant_id"),
            _col("title"),
            _col("price", "REAL"),
        ),
    ),
    TableSchema(name="audit", columns=(_col("id", "INTEGER", primary_key=True), _col("what"))),
]
ROWS = SQLResult(columns=("n",), rows=((42,),))


class ShopFake(FakeShopDatabase):
    """Scripted results for generated queries; sample queries of the catalog get no rows."""

    async def execute_readonly(
        self, sql: str, *, params: Mapping[str, Any] | None = None, timeout_s: float = 5.0
    ) -> SQLResult:
        if " AS value, count(*) AS n FROM " in sql:
            return SQLResult(columns=("value", "n"), rows=())
        return await super().execute_readonly(sql, params=params, timeout_s=timeout_s)


def answer(sql: str, reasoning: str = "Counts orders.", tables: Sequence[str] = ()) -> str:
    return json.dumps({"sql": sql, "tables": list(tables), "reasoning": reasoning})


class World:
    def __init__(self) -> None:
        self.shop = ShopFake(tables=TABLES)
        self.embedder = FakeEmbedder(dimension=64)
        self.vectors = InMemoryVectorStore()
        self.knowledge = InMemoryKnowledgeRepository()
        self.catalog = SchemaCatalog(
            shop=self.shop, annotations=InMemorySchemaAnnotationRepository()
        )
        self.clock = FixedClock(NOW)

    async def index(self, *tables: str) -> None:
        index = IndexSchema(catalog=self.catalog, embedder=self.embedder, vectors=self.vectors)
        await index.execute(TENANT, tables=list(tables) or None)

    async def add_example(
        self, question: str, sql: str, status: ReviewStatus = ReviewStatus.APPROVED
    ) -> SQLExample:
        example = SQLExample(tenant_id=TENANT, question=question, sql=sql, status=status)
        await self.knowledge.save_sql_example(example)
        [vector] = await self.embedder.embed_documents([question])
        await self.vectors.upsert([sql_example_record(example, vector)])
        return example

    async def add_pattern(self, example_id: int, question: str, sql: str) -> None:
        pattern = GretelExample(
            id=example_id,
            question=question,
            sql=sql,
            context="CREATE TABLE sales (id INT, amount INT);",
            domain="retail",
            complexity="basic SQL",
        )
        [vector] = await self.embedder.embed_documents([question])
        await self.vectors.upsert([gretel_record(TENANT, pattern, vector)])

    def generate(self, llm: FakeLLM, **kwargs: Any) -> GenerateSQL:
        return GenerateSQL(
            llm=llm,
            embedder=self.embedder,
            vectors=self.vectors,
            knowledge=self.knowledge,
            catalog=self.catalog,
            validator=SQLValidator(row_limit=200, timezone=ZoneInfo("Asia/Dhaka")),
            shop=self.shop,
            clock=self.clock,
            **kwargs,
        )


@pytest.fixture
async def world() -> World:
    w = World()
    await w.index()
    return w


def system_prompt(llm: FakeLLM, call: int = 0) -> str:
    message = llm.calls[call][0]
    assert message.role == "system"
    return message.content


# --------------------------------------------------------------------------- happy path


async def test_runs_the_validated_query_for_the_tenant(world: World) -> None:
    world.shop.results = [ROWS]
    llm = FakeLLM([answer("SELECT COUNT(*) AS n FROM orders WHERE status = 'delivered'")])
    result = await world.generate(llm).execute(TENANT, "How many orders were delivered?")

    assert result.attempts == 1
    assert result.result == ROWS
    assert result.query.validated
    assert result.sql == "SELECT COUNT(*) AS n FROM orders WHERE status = 'delivered'"
    assert result.query.tables == ("orders",)
    assert result.query.reasoning == "Counts orders."
    [executed] = world.shop.executed
    assert executed == result.query.sql
    assert "WHERE tenant_id = :tenant_id" in executed
    assert world.shop.params == [{"tenant_id": TENANT, "now": "2026-12-01 02:30:00"}]
    assert llm.calls[0][1] == LLMMessage("user", "How many orders were delivered?")


async def test_prompt_shows_found_and_joined_tables_and_shop_time(world: World) -> None:
    world.shop.results = [ROWS]
    llm = FakeLLM([answer("SELECT COUNT(*) FROM orders")])
    generate = world.generate(llm, schema_top_k=1)
    result = await generate.execute(TENANT, "orders status delivered total")

    prompt = system_prompt(llm)
    assert result.result == ROWS
    assert result.context.tables == ("orders", "customers")  # found, then its join target
    assert "Table: orders" in prompt
    assert "Table: customers" in prompt
    assert "Table: products" not in prompt
    assert "Table: audit" not in prompt  # no tenant_id: not in the catalog
    assert "tenant_id" not in prompt.split("## Rules")[0]
    assert "Tuesday 2026-12-01" in prompt
    assert "02:30 (Asia/Dhaka)" in prompt
    assert "at most 200 rows" in prompt
    assert "customers.name, customers.email" in prompt  # personal data, by name


async def test_every_table_is_shown_when_nothing_is_indexed() -> None:
    world = World()  # not indexed
    llm = FakeLLM([answer("SELECT COUNT(*) FROM products")])
    result = await world.generate(llm).execute(TENANT, "How many products?")
    assert result.context.tables == ("customers", "orders", "products")


async def test_schema_hits_for_tables_that_left_the_catalog_are_ignored(world: World) -> None:
    world.shop.tables = [t for t in TABLES if t.name != "products"]  # dropped table
    llm = FakeLLM([answer("SELECT COUNT(*) FROM orders")])
    result = await world.generate(llm, schema_top_k=3).execute(TENANT, "products title price")
    assert "products" not in result.context.tables
    assert "Table: products" not in system_prompt(llm)


async def test_only_approved_tenant_examples_are_shown_with_their_stored_sql(
    world: World,
) -> None:
    approved = await world.add_example("How many orders last month?", "SELECT 1 AS indexed")
    await world.knowledge.save_sql_example(  # admin edit after indexing
        SQLExample(
            id=approved.id,
            tenant_id=TENANT,
            question=approved.question,
            sql="SELECT 2 AS edited",
            status=ReviewStatus.APPROVED,
        )
    )
    await world.add_example("How many orders pending?", "SELECT 3", ReviewStatus.PENDING)
    await world.add_example("How many orders rejected?", "SELECT 4", ReviewStatus.REJECTED)
    ghost = SQLExample(tenant_id=TENANT, question="How many orders ghost?", sql="SELECT 5")
    [vector] = await world.embedder.embed_documents([ghost.question])
    await world.vectors.upsert([sql_example_record(ghost, vector)])  # vector without a row

    llm = FakeLLM([answer("SELECT COUNT(*) FROM orders")])
    result = await world.generate(llm).execute(TENANT, "How many orders?")

    assert [e.sql for e in result.context.examples] == ["SELECT 2 AS edited"]
    prompt = system_prompt(llm)
    assert "SELECT 2 AS edited" in prompt
    for hidden in ("SELECT 1 AS indexed", "SELECT 3", "SELECT 4", "SELECT 5"):
        assert hidden not in prompt


async def test_gretel_patterns_are_shown_with_their_own_schema(world: World) -> None:
    await world.add_pattern(7, "Total sales amount per store?", "SELECT SUM(amount) FROM sales")
    llm = FakeLLM([answer("SELECT SUM(total) FROM orders")])
    result = await world.generate(llm).execute(TENANT, "Total sales amount?")

    assert [p.sql for p in result.context.patterns] == ["SELECT SUM(amount) FROM sales"]
    patterns = system_prompt(llm).split("## Query patterns from other databases")[1]
    assert "Borrow only the technique" in patterns
    assert "CREATE TABLE sales" in patterns
    assert result.context.examples == ()


async def test_examples_and_patterns_are_capped_and_can_be_turned_off(world: World) -> None:
    for i in range(3):
        await world.add_example(f"How many orders {i}?", f"SELECT {i}")
        await world.add_pattern(i, f"How many orders sales {i}?", f"SELECT {i} FROM sales")  # noqa: S608
    llm = FakeLLM([answer("SELECT 1"), answer("SELECT 1")])
    capped = await world.generate(llm, example_top_k=2, pattern_top_k=1).execute(
        TENANT, "How many orders?"
    )
    assert (len(capped.context.examples), len(capped.context.patterns)) == (2, 1)

    off = await world.generate(llm, example_top_k=0, pattern_top_k=0).execute(
        TENANT, "How many orders?"
    )
    assert (off.context.examples, off.context.patterns) == ((), ())
    assert "## Examples" not in system_prompt(llm, call=1)


async def test_other_tenants_knowledge_is_never_shown(world: World) -> None:
    other = SQLExample(
        tenant_id="acme", question="How many orders?", sql="SELECT 99", status=ReviewStatus.APPROVED
    )
    await world.knowledge.save_sql_example(other)
    [vector] = await world.embedder.embed_documents([other.question])
    await world.vectors.upsert([sql_example_record(other, vector)])
    await world.vectors.upsert(
        [
            VectorRecord(
                id="schema:acme:orders",
                tenant_id="acme",
                kind=KnowledgeKind.SCHEMA,
                text="Table: orders\nSECRET acme card",
                embedding=tuple(vector),
                metadata=freeze({"table": "orders"}),
            )
        ]
    )
    llm = FakeLLM([answer("SELECT 1")])
    await world.generate(llm).execute(TENANT, "How many orders?")
    prompt = system_prompt(llm)
    assert "SELECT 99" not in prompt
    assert "SECRET" not in prompt


# --------------------------------------------------------------------------- repair


async def test_a_refused_query_is_repaired(world: World) -> None:
    world.shop.results = [ROWS]
    llm = FakeLLM(
        [answer("DELETE FROM orders"), answer("SELECT COUNT(*) AS n FROM orders", "Fixed.")]
    )
    result = await world.generate(llm).execute(TENANT, "How many orders?")

    assert result.attempts == 2
    assert result.result == ROWS
    assert result.query.reasoning == "Fixed."
    assert len(world.shop.executed) == 1  # the refused query never reached the database
    repair = llm.calls[1]
    assert repair[:2] == llm.calls[0]  # same system prompt and question
    assert repair[2].role == "assistant"
    assert json.loads(repair[2].content)["sql"] == "DELETE FROM orders"
    assert repair[3].role == "user"
    assert "DELETE FROM orders" in repair[3].content
    assert "Only SELECT queries are allowed" in repair[3].content


async def test_a_database_error_is_repaired_with_its_detail(world: World) -> None:
    world.shop.results = [SQLExecutionFailed(detail="no such column: o.created_at"), ROWS]
    llm = FakeLLM(
        [
            answer("SELECT COUNT(*) FROM orders o WHERE o.created_at > '2026-01-01'"),
            answer("SELECT COUNT(*) FROM orders o WHERE o.order_date > '2026-01-01'"),
        ]
    )
    result = await world.generate(llm).execute(TENANT, "Orders this year?")

    assert result.attempts == 2
    repair = llm.calls[1][-1].content
    assert "no such column: o.created_at" in repair
    assert "o.created_at > '2026-01-01'" in repair  # the model's own SQL...
    assert "tenant_id" not in repair  # ...not the rewritten one


async def test_a_timeout_asks_for_a_faster_query(world: World) -> None:
    world.shop.results = [SQLExecutionFailed(detail="interrupted", timed_out=True), ROWS]
    llm = FakeLLM([answer("SELECT 1"), answer("SELECT 2")])
    await world.generate(llm, timeout_s=3).execute(TENANT, "Orders?")
    assert "longer than 3 s" in llm.calls[1][-1].content


async def test_the_last_error_is_raised_when_repairs_run_out(world: World) -> None:
    llm = FakeLLM([answer("DROP TABLE orders"), answer("SELECT * FROM secrets")])
    with pytest.raises(UnsafeSQL, match="Unknown table"):
        await world.generate(llm, max_retries=1).execute(TENANT, "Orders?")
    assert len(llm.calls) == 2
    assert world.shop.executed == []


async def test_no_repair_when_max_retries_is_zero(world: World) -> None:
    world.shop.results = [SQLExecutionFailed(detail="boom")]
    llm = FakeLLM([answer("SELECT 1")])
    with pytest.raises(SQLExecutionFailed):
        await world.generate(llm, max_retries=0).execute(TENANT, "Orders?")
    assert len(llm.calls) == 1


async def test_default_allows_two_repairs(world: World) -> None:
    llm = FakeLLM([answer("PRAGMA x"), answer("PRAGMA y"), answer("PRAGMA z")])
    with pytest.raises(UnsafeSQL):
        await world.generate(llm).execute(TENANT, "Orders?")
    assert len(llm.calls) == 3


# --------------------------------------------------------------------------- refusals


async def test_an_empty_query_means_not_answerable(world: World) -> None:
    llm = FakeLLM([answer("  ", "The shop has no weather data.")])
    with pytest.raises(SQLNotAnswerable, match="no weather data"):
        await world.generate(llm).execute(TENANT, "Will it rain tomorrow?")
    assert world.shop.executed == []
    assert len(llm.calls) == 1


async def test_not_answerable_has_a_default_reason(world: World) -> None:
    llm = FakeLLM([answer("", "")])
    with pytest.raises(SQLNotAnswerable, match="cannot answer"):
        await world.generate(llm).execute(TENANT, "Weather?")


async def test_blank_question_and_empty_catalog_are_refused(world: World) -> None:
    with pytest.raises(ValidationFailed):
        await world.generate(FakeLLM()).execute(TENANT, "   ")
    world.shop.tables = []
    with pytest.raises(SQLNotAnswerable, match="no tables"):
        await world.generate(FakeLLM()).execute(TENANT, "Orders?")


async def test_settings_are_checked(world: World) -> None:
    with pytest.raises(ValueError, match="schema_top_k"):
        world.generate(FakeLLM(), schema_top_k=0)
    with pytest.raises(ValueError, match="max_retries"):
        world.generate(FakeLLM(), max_retries=-1)


async def test_many_close_patterns_do_not_push_out_the_tenant_examples(world: World) -> None:
    # Both origins share one search; the pool must be deep enough for each to fill its slots.
    for i in range(13):
        await world.add_pattern(i, f"How many orders were delivered {i}?", "SELECT 1 FROM sales")
    await world.add_example("Count of orders", "SELECT COUNT(*) FROM orders")
    llm = FakeLLM([answer("SELECT 1")])
    result = await world.generate(llm).execute(TENANT, "How many orders were delivered?")
    assert [e.sql for e in result.context.examples] == ["SELECT COUNT(*) FROM orders"]
    assert len(result.context.patterns) == 2
