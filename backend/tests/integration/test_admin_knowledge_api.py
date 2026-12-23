"""Reviewing learned knowledge through the real app, vector store and shop database."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest
from fastapi.testclient import TestClient

from kbbot.core.container import Container
from kbbot.domain.models import (
    KnowledgeKind,
    RetrievedChunk,
    SQLExample,
    Tenant,
    VerifiedAnswer,
)
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from tests.fakes import FakeEmbedder
from tests.helpers import bearer

ANSWERS = "/api/v1/admin/verified-answers"
EXAMPLES = "/api/v1/admin/sql-examples"
QUESTION = "How long can I return an item?"


def container_of(client: TestClient) -> Container:
    return client.app.state.container  # type: ignore[attr-defined,no-any-return]


@pytest.fixture
def api(migrated_client: TestClient) -> TestClient:
    container = container_of(migrated_client)
    container.embedder = FakeEmbedder(dimension=container.settings.vector.dim)
    seed_shop_database(
        container.settings.db.shop_db_path,
        tenants={"demo": Volumes(10, 10, 40)},
        today=date(2026, 12, 20),
    )
    migrated_client.portal.call(container.tenants.add, Tenant(id="acme", name="Acme"))  # type: ignore[union-attr]
    return migrated_client


def add_answer(api: TestClient, answer: str = "7 days", approvals: int = 0) -> str:
    item = VerifiedAnswer(tenant_id="demo", question=QUESTION, answer=answer, approvals=approvals)
    api.portal.call(container_of(api).knowledge.save_verified_answer, item)  # type: ignore[union-attr]
    return item.id


def add_example(api: TestClient, sql: str = "SELECT COUNT(*) AS n FROM orders") -> str:
    item = SQLExample(tenant_id="demo", question="Total orders", sql=sql)
    api.portal.call(container_of(api).knowledge.save_sql_example, item)  # type: ignore[union-attr]
    return item.id


def retrieved(api: TestClient) -> list[RetrievedChunk]:
    """What a customer's question finds."""
    found: list[RetrievedChunk] = api.portal.call(  # type: ignore[union-attr]
        container_of(api).retrieve.execute, "demo", QUESTION
    )
    return found


def test_an_answer_is_used_only_while_it_is_approved(api: TestClient) -> None:
    item_id = add_answer(api)
    assert retrieved(api) == []

    approved = api.post(f"{ANSWERS}/{item_id}/approve")
    assert approved.status_code == 200
    assert (approved.json()["status"], approved.json()["edited"]) == ("approved", False)
    [hit] = retrieved(api)
    assert hit.from_verified
    assert hit.text.endswith("Answer: 7 days")

    edited = api.patch(f"{ANSWERS}/{item_id}", json={"answer": "14 days"}).json()
    assert (edited["answer"], edited["edited"], edited["status"]) == ("14 days", True, "approved")
    assert retrieved(api)[0].text.endswith("Answer: 14 days")

    assert api.post(f"{ANSWERS}/{item_id}/reject").json()["status"] == "rejected"
    assert retrieved(api) == []
    store = container_of(api).vector_store
    ids = api.portal.call(store.list_ids, "demo", KnowledgeKind.VERIFIED_ANSWER)  # type: ignore[union-attr]
    assert ids == []


def test_the_queue_is_filtered_and_paged(api: TestClient) -> None:
    ids = [add_answer(api, f"{i} days", approvals=i) for i in range(3)]
    api.post(f"{ANSWERS}/{ids[2]}/reject")

    pending = api.get(ANSWERS, params={"status": "pending"}).json()
    assert ([i["id"] for i in pending["items"]], pending["total"]) == ([ids[1], ids[0]], 2)
    page = api.get(ANSWERS, params={"limit": 1, "offset": 1}).json()
    assert ([i["id"] for i in page["items"]], page["total"]) == ([ids[1]], 3)
    assert api.get(ANSWERS, params={"status": "new"}).status_code == 422
    assert api.get(ANSWERS, headers=bearer(api, tenant_id="acme")).json() == {
        "items": [],
        "total": 0,
    }


def test_sql_examples_are_test_run(api: TestClient) -> None:
    item_id = add_example(api, "SELECT no_column FROM orders")
    failed = api.post(f"{EXAMPLES}/{item_id}/approve")
    assert failed.status_code == 422
    assert "no such column: no_column" in failed.json()["detail"]

    for sql, status in [
        ("DELETE FROM orders", 400),
        ("SELECT * FROM sqlite_master", 400),
        ("SELECT nope FROM orders", 422),
        ("", 422),
    ]:
        response = api.patch(f"{EXAMPLES}/{item_id}", json={"sql": sql})
        assert response.status_code == status, sql
    sql = "SELECT COUNT(*) AS n FROM orders"
    assert api.patch(f"{EXAMPLES}/{item_id}", json={"sql": sql}).json()["sql"] == sql
    assert api.post(f"{EXAMPLES}/{item_id}/approve").json()["status"] == "approved"

    container = container_of(api)
    context = api.portal.call(container.generate_sql.context, "demo", "Total orders", {})  # type: ignore[union-attr]
    assert [e.sql for e in context.examples] == [sql]
    api.post(f"{EXAMPLES}/{item_id}/reject")
    context = api.portal.call(container.generate_sql.context, "demo", "Total orders", {})  # type: ignore[union-attr]
    assert context.examples == ()


@pytest.mark.parametrize("base", [ANSWERS, EXAMPLES])
def test_bad_requests(api: TestClient, base: str) -> None:
    item_id = add_answer(api) if base == ANSWERS else add_example(api)
    for body in ({}, {"question": None}, {"status": "approved"}, {"question": "a" * 2001}):
        assert api.patch(f"{base}/{item_id}", json=body).status_code == 422
    assert api.patch(f"{base}/{item_id}", json={"question": " "}).status_code == 422
    acme = bearer(api, tenant_id="acme")
    for response in (
        api.post(f"{base}/missing/approve"),
        api.post(f"{base}/{item_id}/approve", headers=acme),
        api.post(f"{base}/{item_id}/reject", headers=acme),
        api.patch(f"{base}/{item_id}", json={"question": "Mine?"}, headers=acme),
    ):
        assert response.status_code == 404
    assert api.get(base).json()["items"][0]["status"] == "pending"


@pytest.mark.parametrize("base", [ANSWERS, EXAMPLES])
def test_changes_are_refused_for_a_text_that_is_not_the_newest(api: TestClient, base: str) -> None:
    item_id = add_answer(api) if base == ANSWERS else add_example(api)
    read = api.get(base).json()["items"][0]["updated_at"]
    now = api.patch(f"{base}/{item_id}", json={"question": "Newer?", "updated_at": read}).json()
    assert now["question"] == "Newer?"

    for response in (
        api.post(f"{base}/{item_id}/approve", json={"updated_at": read}),
        api.post(f"{base}/{item_id}/reject", json={"updated_at": read}),
        api.patch(f"{base}/{item_id}", json={"question": "Mine?", "updated_at": read}),
    ):
        assert response.status_code == 409
        assert response.json()["type"].endswith(":conflict")
    assert api.get(base).json()["items"] == [now]
    # A version alone is no edit.
    only_version = api.patch(f"{base}/{item_id}", json={"updated_at": now["updated_at"]})
    assert only_version.status_code == 422

    approved = api.post(f"{base}/{item_id}/approve", json={"updated_at": now["updated_at"]})
    assert approved.json()["status"] == "approved"
    again = {"updated_at": approved.json()["updated_at"]}
    assert api.post(f"{base}/{item_id}/reject", json=again).json()["status"] == "rejected"


def test_edited_survives_the_database(api: TestClient) -> None:
    item_id = add_answer(api)
    knowledge = container_of(api).knowledge
    stored = api.portal.call(knowledge.get_verified_answer, "demo", item_id)  # type: ignore[union-attr]
    api.portal.call(knowledge.save_verified_answer, replace(stored, edited=True))  # type: ignore[union-attr]
    assert api.get(ANSWERS).json()["items"][0]["edited"] is True
