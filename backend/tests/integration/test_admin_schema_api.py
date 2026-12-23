"""Admin schema catalog endpoints over a migrated app DB and a seeded shop database."""

from collections.abc import Sequence
from datetime import date

import pytest
from fastapi.testclient import TestClient

from kbbot.core.container import Container
from kbbot.core.errors import ServiceUnavailable
from kbbot.domain.models import KnowledgeKind
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from tests.fakes import FakeEmbedder

BASE = "/api/v1/admin/schema"


def container_of(client: TestClient) -> Container:
    return client.app.state.container  # type: ignore[attr-defined,no-any-return]


@pytest.fixture
def api(migrated_client: TestClient) -> TestClient:
    container = container_of(migrated_client)
    container.embedder = FakeEmbedder(dimension=container.settings.vector.dim)
    seed_shop_database(
        container.settings.db.shop_db_path,
        tenants={"demo": Volumes(30, 20, 120)},
        today=date(2026, 12, 20),
    )
    return migrated_client


def test_list_and_get_tables(api: TestClient) -> None:
    listed = api.get(f"{BASE}/tables")
    assert listed.status_code == 200
    names = [t["name"] for t in listed.json()["items"]]
    assert names == sorted(names)
    assert "orders" in names

    card = api.get(f"{BASE}/tables/orders").json()
    status = next(c for c in card["columns"] if c["name"] == "status")
    assert status["note"] == "pending|processing|shipped|delivered|cancelled|returned"
    assert status["annotation"] is None
    assert status["samples"]
    assert card["text"].startswith("Table: orders")
    assert all(c["name"] != "tenant_id" for c in card["columns"])
    email = next(
        c for c in api.get(f"{BASE}/tables/customers").json()["columns"] if c["name"] == "email"
    )
    assert email["sensitive"]
    assert email["samples"] == []


def test_put_saves_descriptions_and_reindexes(api: TestClient) -> None:
    response = api.put(
        f"{BASE}/tables/orders",
        json={"description": "Customer orders", "columns": {"status": "Where the order is"}},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["annotation"] == "Customer orders"
    status = next(c for c in body["columns"] if c["name"] == "status")
    assert status["description"] == "Where the order is"

    again = api.get(f"{BASE}/tables/orders").json()
    assert again["description"] == "Customer orders"
    summary = next(t for t in api.get(f"{BASE}/tables").json()["items"] if t["name"] == "orders")
    assert summary["annotated"] == 1

    record = container_of(api).vector_store
    hits = api.portal.call(  # type: ignore[union-attr]
        record.search_keyword, "Customer orders", "demo", [KnowledgeKind.SCHEMA], 3
    )
    assert "schema:demo:orders" in {h.id for h in hits}


def test_put_refuses_to_replace_descriptions_nobody_has_read(api: TestClient) -> None:
    read = api.get(f"{BASE}/tables/orders").json()["version"]
    mine = {"description": "Mine", "version": read}
    saved = api.put(f"{BASE}/tables/orders", json=mine).json()
    late = api.put(f"{BASE}/tables/orders", json={"description": "Late", "version": read})
    assert late.status_code == 409
    assert late.json()["type"].endswith(":conflict")
    assert api.get(f"{BASE}/tables/orders").json() == saved
    again = api.put(
        f"{BASE}/tables/orders", json={"description": "Late", "version": saved["version"]}
    )
    assert again.json()["annotation"] == "Late"


@pytest.mark.parametrize(
    ("table", "body", "status"),
    [
        ("nope", {}, 404),
        ("orders", {"columns": {"nope": "x"}}, 422),
        ("orders", {"description": "x" * 1001}, 422),
        ("orders", {"columns": {"status": 5}}, 422),
    ],
)
def test_put_errors(api: TestClient, table: str, body: dict[str, object], status: int) -> None:
    assert api.put(f"{BASE}/tables/{table}", json=body).status_code == status


class BrokenEmbedder(FakeEmbedder):
    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        raise ServiceUnavailable("The local models are not installed.")


def test_put_without_an_embedding_model_saves_nothing(api: TestClient) -> None:
    container_of(api).embedder = BrokenEmbedder()
    response = api.put(f"{BASE}/tables/orders", json={"description": "lost"})
    assert response.status_code == 503
    assert api.get(f"{BASE}/tables/orders").json()["annotation"] is None


def test_index_runs_as_a_background_job(api: TestClient) -> None:
    response = api.post(f"{BASE}/index", json={"tables": ["orders", "payments"]})
    assert response.status_code == 202
    job = response.json()
    assert job["kind"] == "index_schema"
    assert response.headers["Location"] == f"/api/v1/jobs/{job['id']}"
    container = container_of(api)
    api.portal.call(container.job_queue.join)  # type: ignore[union-attr]
    done = api.get(f"/api/v1/jobs/{job['id']}").json()
    assert done["status"] == "succeeded"
    assert done["counts"]["documents_ingested"] == 2

    typo = api.post(f"{BASE}/index", json={"tables": ["order"]})
    assert typo.status_code == 422
    assert "order" in typo.json()["detail"]

    everything = api.post(f"{BASE}/index").json()
    api.portal.call(container.job_queue.join)  # type: ignore[union-attr]
    assert api.get(f"/api/v1/jobs/{everything['id']}").json()["counts"]["documents_ingested"] == 8


def test_a_missing_shop_database_is_a_503(migrated_client: TestClient) -> None:
    response = migrated_client.get(f"{BASE}/tables")
    assert response.status_code == 503
    assert "seed_shop_db" in response.json()["detail"]
