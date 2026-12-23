"""Table cards, schema indexing and admin annotations over a seeded shop database."""

import asyncio
import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from kbbot.application.sql.schema_catalog import (
    AnnotateTable,
    IndexSchema,
    SchemaCatalog,
    TableCard,
    is_sensitive,
    schema_vector_id,
)
from kbbot.core.errors import (
    Conflict,
    NotFound,
    ServiceUnavailable,
    SQLExecutionFailed,
    ValidationFailed,
)
from kbbot.domain.models import (
    ColumnSchema,
    IngestionJob,
    KnowledgeKind,
    SchemaAnnotation,
    TableSchema,
)
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from kbbot.infrastructure.shop.sqlite_shop_db import SqliteShopDatabase
from tests.fakes import (
    FakeEmbedder,
    FakeShopDatabase,
    InMemorySchemaAnnotationRepository,
    InMemoryVectorStore,
)

TENANTS = {"demo": Volumes(customers=40, products=30, orders=200), "acme": Volumes(5, 5, 12)}


@pytest.fixture(scope="module")
def shop_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("shop") / "shop.db"
    seed_shop_database(path, tenants=TENANTS, today=date(2026, 12, 20))
    return path


class Env:
    def __init__(self, shop_path: Path) -> None:
        self.shop = SqliteShopDatabase(shop_path)
        self.annotations = InMemorySchemaAnnotationRepository()
        self.embedder = FakeEmbedder(dimension=512)
        self.vectors = InMemoryVectorStore()
        self.catalog = SchemaCatalog(shop=self.shop, annotations=self.annotations)
        self.index = IndexSchema(catalog=self.catalog, embedder=self.embedder, vectors=self.vectors)
        self.annotate = AnnotateTable(
            catalog=self.catalog,
            annotations=self.annotations,
            index=self.index,
            vectors=self.vectors,
        )


@pytest.fixture
def env(shop_path: Path) -> Env:
    return Env(shop_path)


def values(shop_path: Path, sql: str, *params: object) -> set[object]:
    with sqlite3.connect(shop_path) as connection:
        return {row[0] for row in connection.execute(sql, params)}


# --------------------------------------------------------------------------- cards


async def test_cards_describe_every_tenant_table_without_the_tenant_column(env: Env) -> None:
    cards = {c.name: c for c in await env.catalog.cards("demo")}
    assert set(cards) == {
        "categories",
        "customers",
        "order_items",
        "orders",
        "payments",
        "products",
        "returns",
        "shipments",
    }
    for card in cards.values():
        assert card.column("tenant_id") is None
        assert "tenant_id" not in card.text
    items = cards["order_items"]
    assert items.column("order_id").references == "orders.id"  # type: ignore[union-attr]
    assert "- order_id (INTEGER) -> orders.id" in items.text
    assert "- id (INTEGER, primary key)" in items.text


async def test_ddl_comments_and_samples_make_the_card(env: Env, shop_path: Path) -> None:
    orders = await env.catalog.card("demo", "orders")
    status = orders.column("status")
    assert status is not None
    assert status.description == "pending|processing|shipped|delivered|cancelled|returned"
    assert status.samples[0] == "delivered"  # the most common value comes first
    assert len(status.samples) == 3
    assert set(status.samples) <= values(shop_path, "SELECT status FROM orders")
    fee = orders.column("shipping_fee")
    assert fee is not None
    assert set(fee.samples) <= {"0", "60", "120"}  # whole taka, not "60.0"
    line = next(line for line in orders.text.splitlines() if line.startswith("- status"))
    assert line.startswith("- status (TEXT): pending|processing")
    assert "Examples: delivered" in line


async def test_samples_come_from_the_tenant_only(env: Env, shop_path: Path) -> None:
    for tenant in ("demo", "acme"):
        products = await env.catalog.card(tenant, "products")
        names = products.column("name")
        assert names is not None
        own = values(shop_path, "SELECT name FROM products WHERE tenant_id = ?", tenant)
        assert names.samples
        assert set(names.samples) <= own


async def test_keys_and_personal_data_are_never_sampled(env: Env) -> None:
    customers = await env.catalog.card("demo", "customers")
    for column in ("id", "name", "email", "phone", "address"):
        card = customers.column(column)
        assert card is not None
        assert card.samples == (), column
    assert customers.column("city").samples  # type: ignore[union-attr]
    assert customers.column("email").sensitive  # type: ignore[union-attr]
    orders = await env.catalog.card("demo", "orders")
    assert orders.column("shipping_address").samples == ()  # type: ignore[union-attr]
    assert orders.column("customer_id").samples == ()  # type: ignore[union-attr]
    assert "@" not in "\n".join(c.text for c in await env.catalog.cards("demo"))


@pytest.mark.parametrize(
    ("table", "column", "sensitive"),
    [
        ("customers", "name", True),
        ("products", "name", False),
        ("customers", "email", True),
        ("orders", "shipping_address", True),
        ("users", "password_hash", True),
        ("payments", "card_number", True),
        ("customers", "date_of_birth", True),
        ("orders", "status", False),
        ("shipments", "tracking_number", True),
        ("shipments", "courier", False),
    ],
)
def test_is_sensitive(table: str, column: str, sensitive: bool) -> None:
    assert is_sensitive(table, column) is sensitive


async def test_tables_without_a_tenant_column_are_not_offered(tmp_path: Path) -> None:
    path = tmp_path / "shop.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            "CREATE TABLE settings (key TEXT, value TEXT);"
            "CREATE TABLE items (id INTEGER PRIMARY KEY, tenant_id TEXT, label TEXT);"
            "INSERT INTO items VALUES (1, 'demo', 'a'), (2, 'demo', 'a'), (3, 'acme', 'z');"
        )
    catalog = SchemaCatalog(
        shop=SqliteShopDatabase(path), annotations=InMemorySchemaAnnotationRepository()
    )
    assert [c.name for c in await catalog.cards("demo")] == ["items"]
    with pytest.raises(NotFound):
        await catalog.card("demo", "settings")
    items = await catalog.card("demo", "items")
    assert items.column("label").samples == ("a",)  # type: ignore[union-attr]


async def test_sample_failures_only_cost_the_samples() -> None:
    table = TableSchema(
        name="orders",
        columns=(
            ColumnSchema(name="tenant_id", type="TEXT"),
            ColumnSchema(name="status", type="TEXT", description="order state"),
        ),
    )
    shop = FakeShopDatabase(tables=[table], results=[SQLExecutionFailed(detail="locked")])
    catalog = SchemaCatalog(shop=shop, annotations=InMemorySchemaAnnotationRepository())
    card = await catalog.card("demo", "orders")
    assert card.column("status").samples == ()  # type: ignore[union-attr]
    assert card.column("status").description == "order state"  # type: ignore[union-attr]
    assert shop.params == [{"tenant_id": "demo"}]  # samples are tenant-scoped


async def test_cards_can_be_limited_to_some_tables(env: Env) -> None:
    cards = await env.catalog.cards("demo", tables=["orders", "nope", "customers"])
    assert [c.name for c in cards] == ["customers", "orders"]


# --------------------------------------------------------------------------- indexing


async def test_index_embeds_one_schema_record_per_table(env: Env) -> None:
    assert await env.index.execute("demo") == 8
    records = env.vectors.records
    assert set(records) == {schema_vector_id("demo", t) for t in (await env.catalog.tables())}
    orders = records["schema:demo:orders"]
    assert orders.kind is KnowledgeKind.SCHEMA
    assert orders.tenant_id == "demo"
    assert orders.metadata["table"] == "orders"
    assert orders.text == (await env.catalog.card("demo", "orders")).text
    assert orders.document_id is None

    assert await env.index.execute("demo") == 8  # idempotent: same ids
    assert len(env.vectors.records) == 8
    assert await env.index.execute("acme", tables=["orders"]) == 1
    assert "schema:acme:orders" in env.vectors.records


async def test_a_full_reindex_removes_cards_of_tables_that_are_gone(env: Env) -> None:
    gone = replace(
        (await env.index.records("demo", [await env.catalog.card("demo", "orders")]))[0],
        id=schema_vector_id("demo", "old_table"),
    )
    other_tenant = replace(gone, tenant_id="acme", id=schema_vector_id("acme", "old_table"))
    await env.vectors.upsert([gone, other_tenant])
    await env.index.execute("demo", tables=["orders"])  # a partial re-index keeps it
    assert gone.id in env.vectors.records
    await env.index.execute("demo")
    assert gone.id not in env.vectors.records
    assert len(await env.vectors.list_ids("demo", KnowledgeKind.SCHEMA)) == 8
    assert other_tenant.id in env.vectors.records


async def test_index_job_reports_counts(env: Env) -> None:
    job = IngestionJob(tenant_id="demo", kind="index_schema")
    done = await env.index.handle_job(job, {"tables": ["orders", "payments"]})
    assert (done.counts.documents_seen, done.counts.documents_ingested) == (2, 2)
    everything = await env.index.handle_job(job, {})
    assert everything.counts.documents_ingested == 8


async def test_found_cards_answer_questions(env: Env) -> None:
    await env.index.execute("demo")
    query = await env.embedder.embed_query("courier and tracking_number of shipments")
    hits = await env.vectors.search_vector(query, "demo", [KnowledgeKind.SCHEMA], 2)
    assert "shipments" in {h.metadata["table"] for h in hits}


# --------------------------------------------------------------------------- annotations


async def test_annotations_win_over_notes_and_reindex_the_card(env: Env) -> None:
    card = await env.annotate.execute(
        "demo",
        "orders",
        description="One row per customer order.",
        columns={
            "status": "Delivery state; 'returned' means the refund was accepted.",
            "total": " ",
        },
    )
    assert card.description == "One row per customer order."
    status = card.column("status")
    assert status is not None
    assert status.annotation == "Delivery state; 'returned' means the refund was accepted."
    assert status.note == "pending|processing|shipped|delivered|cancelled|returned"
    assert status.description == status.annotation
    total = card.column("total")
    assert total is not None
    assert total.annotation is None  # blank -> falls back to the DDL comment
    assert total.description == "subtotal - discount + shipping_fee, BDT"

    stored = await env.annotations.list_annotations("demo")
    assert sorted((a.column_name or "") for a in stored) == ["", "status"]
    record = env.vectors.records["schema:demo:orders"]
    assert "Description: One row per customer order." in record.text
    assert (await env.catalog.card("demo", "orders")).text == record.text


async def test_put_replaces_every_annotation_of_the_table(env: Env) -> None:
    await env.annotate.execute("demo", "orders", description="v1", columns={"status": "s1"})
    await env.annotate.execute("demo", "orders", description=None, columns={"total": "t2"})
    stored = await env.annotations.list_annotations("demo", table_name="orders")
    assert [(a.column_name, a.description) for a in stored] == [("total", "t2")]
    card = await env.catalog.card("demo", "orders")
    assert card.annotation is None
    assert card.column("status").annotation is None  # type: ignore[union-attr]


async def test_annotations_are_per_tenant(env: Env) -> None:
    await env.annotate.execute("demo", "orders", description="Demo orders", columns={})
    assert (await env.catalog.card("acme", "orders")).annotation is None


@pytest.mark.parametrize(
    ("table", "columns", "error"),
    [
        ("nope", {}, NotFound),
        ("orders", {"nope": "x"}, ValidationFailed),
        ("orders", {"tenant_id": "x"}, ValidationFailed),  # handled by the validator
        ("orders", {"status": "x" * 1001}, ValidationFailed),
    ],
)
async def test_invalid_annotations_are_refused(
    env: Env, table: str, columns: dict[str, str | None], error: type[Exception]
) -> None:
    with pytest.raises(error):
        await env.annotate.execute("demo", table, description=None, columns=columns)
    assert await env.annotations.list_annotations("demo") == []


class BrokenEmbedder(FakeEmbedder):
    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        raise ServiceUnavailable("The local models are not installed.")


class GatedEmbedder(FakeEmbedder):
    """The first call waits until ``release`` is set."""

    def __init__(self) -> None:
        super().__init__(dimension=512)
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not self.entered.is_set():
            self.entered.set()
            await self.release.wait()
        return await super().embed_documents(texts)


async def test_a_slow_reindex_cannot_overwrite_a_newer_annotation(env: Env) -> None:
    gated = GatedEmbedder()
    env.index._embedder = gated
    reindex = asyncio.create_task(env.index.execute("demo", tables=["orders"]))
    await gated.entered.wait()  # the re-index has read the old card and is embedding it
    annotate = asyncio.create_task(
        env.annotate.execute("demo", "orders", description="Customer orders", columns={})
    )
    done, _ = await asyncio.wait({annotate}, timeout=0.5)
    assert not done  # waits for the re-index instead of racing it
    gated.release.set()
    await asyncio.gather(reindex, annotate)
    assert "Customer orders" in env.vectors.records["schema:demo:orders"].text


async def test_unknown_tables_are_refused(env: Env) -> None:
    await env.catalog.check_tables(["orders", "payments"])
    with pytest.raises(ValidationFailed, match="nope, order"):
        await env.catalog.check_tables(["orders", "order", "nope"])


async def test_nothing_is_saved_when_the_card_cannot_be_embedded(env: Env) -> None:
    await env.annotate.execute("demo", "orders", description="kept", columns={})
    before = env.vectors.records["schema:demo:orders"]
    env.index._embedder = BrokenEmbedder()
    with pytest.raises(ServiceUnavailable):
        await env.annotate.execute("demo", "orders", description="lost", columns={})
    stored = await env.annotations.list_annotations("demo")
    assert [a.description for a in stored] == ["kept"]
    assert env.vectors.records["schema:demo:orders"] == before


def test_card_text_without_descriptions() -> None:
    card = TableCard(name="t", columns=())
    assert card.text == "Table: t\nColumns:"
    assert replace(card, note="from ddl").description == "from ddl"


def test_annotation_model_rules() -> None:
    with pytest.raises(ValidationFailed, match="description"):
        SchemaAnnotation(tenant_id="demo", table_name="orders", description=" ")
    with pytest.raises(ValidationFailed, match="column"):
        SchemaAnnotation(tenant_id="demo", table_name="orders", description="x", column_name="")


async def test_only_the_descriptions_that_were_read_are_replaced(env: Env) -> None:
    empty = (await env.catalog.card("demo", "orders")).version
    first = await env.annotate.execute(
        "demo", "orders", description="v1", columns={"status": "s1"}, seen=empty
    )
    assert first.version != empty
    assert (await env.catalog.card("demo", "orders")).version == first.version
    assert (await env.catalog.card("acme", "orders")).version == empty

    before = dict(env.vectors.records)
    with pytest.raises(Conflict):
        await env.annotate.execute("demo", "orders", description="mine", columns={}, seen=empty)
    assert (await env.catalog.card("demo", "orders")).annotation == "v1"
    assert env.vectors.records == before

    # The same text at another place is another version.
    moved = await env.annotate.execute(
        "demo", "orders", description="s1", columns={"status": "v1"}, seen=first.version
    )
    assert moved.version != first.version
    back = await env.annotate.execute(
        "demo", "orders", description=None, columns={}, seen=moved.version
    )
    assert back.version == empty


async def test_a_column_that_is_gone_does_not_block_saving(env: Env) -> None:
    old = SchemaAnnotation(
        tenant_id="demo", table_name="orders", column_name="gone", description="x"
    )
    await env.annotations.replace_table_annotations("demo", "orders", [old])
    seen = (await env.catalog.card("demo", "orders")).version
    card = await env.annotate.execute("demo", "orders", description="v", columns={}, seen=seen)
    assert card.annotation == "v"
