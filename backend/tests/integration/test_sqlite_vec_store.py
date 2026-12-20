import math

import pytest

from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import KnowledgeKind, VectorRecord, freeze
from kbbot.infrastructure.vector.sqlite_vec_store import SqliteVecStore, fts_query

pytestmark = pytest.mark.integration

CHUNK = [KnowledgeKind.CHUNK]


def unit(*values: float) -> tuple[float, ...]:
    norm = math.sqrt(sum(v * v for v in values))
    return tuple(v / norm for v in values)


def record(
    rid: str,
    text: str,
    embedding: tuple[float, ...],
    *,
    tenant: str = "t1",
    kind: KnowledgeKind = KnowledgeKind.CHUNK,
    document: str | None = "d1",
) -> VectorRecord:
    return VectorRecord(
        id=rid,
        tenant_id=tenant,
        kind=kind,
        text=text,
        embedding=embedding,
        document_id=document,
        metadata=freeze({"title": text[:10]}),
    )


@pytest.fixture
async def seeded(vector_store: SqliteVecStore) -> SqliteVecStore:
    await vector_store.upsert(
        [
            record("refund", "Refund policy: money back within 7 days", unit(1, 0, 0, 0)),
            record("shipping", "Shipping takes 3 to 5 business days", unit(0, 1, 0, 0)),
            record("bn", "অর্ডার ফেরত দিতে কত দিন লাগে", unit(0, 0, 1, 0), document="d2"),
            record("other", "Refund policy of another shop", unit(1, 0, 0, 0), tenant="t2"),
            record(
                "orders_table",
                "Table orders: id, customer_id, status, total",
                unit(0, 0, 0, 1),
                kind=KnowledgeKind.SCHEMA,
                document=None,
            ),
        ]
    )
    return vector_store


async def test_vector_search_orders_by_similarity_and_filters_tenant(
    seeded: SqliteVecStore,
) -> None:
    hits = await seeded.search_vector(unit(0.9, 0.1, 0, 0), "t1", CHUNK, k=3)

    assert [h.id for h in hits] == ["refund", "shipping", "bn"]
    assert hits[0].score > hits[1].score
    assert hits[0].score == pytest.approx(0.994, abs=1e-3)
    assert hits[0].metadata["title"] == "Refund pol"
    assert hits[0].document_id == "d1"
    assert "other" not in [h.id for h in hits]


async def test_vector_search_filters_kind(seeded: SqliteVecStore) -> None:
    hits = await seeded.search_vector(unit(0, 0, 0, 1), "t1", [KnowledgeKind.SCHEMA], k=5)
    assert [h.id for h in hits] == ["orders_table"]
    assert hits[0].kind is KnowledgeKind.SCHEMA
    assert await seeded.search_vector(unit(1, 0, 0, 0), "t1", [], k=5) == []


async def test_keyword_search_bm25(seeded: SqliteVecStore) -> None:
    hits = await seeded.search_keyword("refund policy?", "t1", CHUNK, k=5)
    assert [h.id for h in hits] == ["refund"]
    assert hits[0].score > 0

    both = await seeded.search_keyword("refund shipping", "t1", CHUNK, k=5)
    assert {h.id for h in both} == {"refund", "shipping"}
    assert await seeded.search_keyword("orders", "t1", CHUNK, k=5) == []
    assert await seeded.search_keyword("?!", "t1", CHUNK, k=5) == []


async def test_keyword_search_bangla(seeded: SqliteVecStore) -> None:
    hits = await seeded.search_keyword("ফেরত কত দিন?", "t1", CHUNK, k=5)
    assert [h.id for h in hits] == ["bn"]


async def test_upsert_replaces_existing_item(seeded: SqliteVecStore) -> None:
    await seeded.upsert([record("refund", "Exchange only, no cash back", unit(0, 1, 0, 0))])

    assert await seeded.search_keyword("refund", "t1", CHUNK, k=5) == []
    exchange = await seeded.search_keyword("exchange", "t1", CHUNK, k=5)
    assert [h.id for h in exchange] == ["refund"]
    nearest = await seeded.search_vector(unit(0, 1, 0, 0), "t1", CHUNK, k=2)
    assert {h.id for h in nearest} == {"refund", "shipping"}


async def test_delete_by_document_removes_vectors_and_text(seeded: SqliteVecStore) -> None:
    assert await seeded.delete_by_document("t2", "d1") == 1  # only t2's own item
    assert await seeded.delete_by_document("t1", "d1") == 2

    remaining = await seeded.search_vector(unit(1, 0, 0, 0), "t1", CHUNK, k=5)
    assert [h.id for h in remaining] == ["bn"]
    assert await seeded.search_keyword("refund shipping", "t1", CHUNK, k=5) == []


async def test_delete_by_document_keeps_listed_ids(seeded: SqliteVecStore) -> None:
    await seeded.upsert([record("refund_v2", "Refund policy v2", unit(1, 1, 0, 0))])

    assert await seeded.delete_by_document("t1", "d1", keep_ids=["refund_v2"]) == 2
    hits = await seeded.search_keyword("refund", "t1", CHUNK, k=10)
    assert [h.id for h in hits] == ["refund_v2"]
    assert await seeded.delete_by_document("t1", "d1", keep_ids=["refund_v2"]) == 0


async def test_delete_ids(seeded: SqliteVecStore) -> None:
    assert await seeded.delete_ids("t1", ["shipping", "other"]) == 1
    assert await seeded.delete_ids("t1", []) == 0
    hits = await seeded.search_vector(unit(0, 1, 0, 0), "t1", CHUNK, k=5)
    assert "shipping" not in [h.id for h in hits]


async def test_list_ids_by_tenant_and_kind(seeded: SqliteVecStore) -> None:
    assert await seeded.list_ids("t1", KnowledgeKind.CHUNK) == ["bn", "refund", "shipping"]
    assert await seeded.list_ids("t1", KnowledgeKind.SCHEMA) == ["orders_table"]
    assert await seeded.list_ids("t2", KnowledgeKind.CHUNK) == ["other"]
    assert await seeded.list_ids("t2", KnowledgeKind.SCHEMA) == []


async def test_dimension_is_validated(vector_store: SqliteVecStore) -> None:
    with pytest.raises(ValidationFailed):
        await vector_store.upsert([record("x", "text", (1.0, 0.0))])
    with pytest.raises(ValidationFailed):
        await vector_store.search_vector([1.0], "t1", CHUNK, k=1)


async def test_data_persists_across_connections(seeded: SqliteVecStore, tmp_path: object) -> None:
    await seeded.close()
    hits = await seeded.search_keyword("shipping", "t1", CHUNK, k=1)  # reopens lazily
    assert [h.id for h in hits] == ["shipping"]


def test_fts_query_escapes_syntax() -> None:
    assert fts_query('refund AND "drop" OR -x*') == '"refund" OR "and" OR "drop" OR "or" OR "x"'
    assert fts_query("কত দিন।") == '"কত" OR "দিন"'
    assert fts_query("!!!") is None
