"""Rating answers through the real app: votes add up, and the learned answer is used."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from kbbot.core.config import Settings
from kbbot.core.container import Container
from kbbot.domain.models import KnowledgeKind, ReviewStatus, SQLExample, VerifiedAnswer
from kbbot.main import create_app
from tests.fakes import FakeEmbedder, FakeLLM
from tests.helpers import bearer, sign_in

QUESTION = "Can items be returned?"
ROUTE = json.dumps({"route": "rag", "reason": "policy"})


def container_of(client: TestClient) -> Container:
    return client.app.state.container  # type: ignore[attr-defined,no-any-return]


@pytest.fixture
def client(migrated_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(migrated_settings)) as client:
        sign_in(client)
        container_of(client).embedder = FakeEmbedder(dimension=migrated_settings.vector.dim)
        upload = {"file": ("returns.md", b"# Returns\n\nItems can be returned in 7 days.")}
        client.post("/api/v1/sources/upload", files=upload)
        client.portal.call(container_of(client).job_queue.join)  # type: ignore[union-attr]
        yield client


def ask(client: TestClient, user: str, reply: str = "Yes, in 7 days [1].") -> dict[str, str]:
    """The ``meta`` event."""
    llm = FakeLLM([ROUTE, reply])
    container_of(client).llm = llm
    response = client.post(
        "/api/v1/chat", json={"question": QUESTION}, headers=bearer(client, user)
    )
    assert "event: done" in response.text, response.text
    meta: dict[str, str] = json.loads(response.text.split("\n")[1].removeprefix("data: "))
    return meta


def rate(client: TestClient, message_id: str, user: str, **body: str) -> int:
    url = f"/api/v1/messages/{message_id}/feedback"
    return client.post(url, json=body, headers=bearer(client, user)).status_code


def learned(client: TestClient) -> VerifiedAnswer:
    repository = container_of(client).knowledge
    [item] = client.portal.call(repository.list_verified_answers, "demo")  # type: ignore[union-attr]
    return item


def test_three_users_teach_an_answer_that_is_then_reused(client: TestClient) -> None:
    for i, user in enumerate(("u1", "u2", "u3"), start=1):
        message_id = ask(client, user)["message_id"]
        assert rate(client, message_id, user, rating="up") == 200
        assert rate(client, message_id, user, rating="up") == 200  # a second click
        assert learned(client).approvals == i
    item = learned(client)
    assert (item.status, item.answer) == (ReviewStatus.APPROVED, "Yes, in 7 days.")

    meta = ask(client, "u4")
    url = f"/api/v1/conversations/{meta['conversation_id']}"
    message = client.get(url, headers=bearer(client, "u4")).json()["messages"][-1]
    assert message["from_verified"] is True
    assert message["citations"][0]["title"] == QUESTION
    prompt = container_of(client).llm.calls[-1][1].content  # type: ignore[attr-defined]
    assert "Answer: Yes, in 7 days.\n" in prompt


def test_an_admin_cannot_approve_a_text_that_was_replaced_meanwhile(client: TestClient) -> None:
    container_of(client).settings.learning.auto_approve_threshold = 0
    queue = "/api/v1/admin/verified-answers"
    rate(client, ask(client, "u1")["message_id"], "u1", rating="up")
    [read] = client.get(queue).json()["items"]
    rate(client, ask(client, "u2")["message_id"], "u2", rating="up")  # one more vote, same text
    [now] = client.get(queue).json()["items"]
    assert (now["approvals"], now["updated_at"]) == (2, read["updated_at"])

    rate(client, ask(client, "u3", "No, never [1].")["message_id"], "u3", rating="up")
    url = f"{queue}/{read['id']}/approve"
    refused = client.post(url, json={"updated_at": read["updated_at"]})
    assert (refused.status_code, learned(client).status) == (409, ReviewStatus.PENDING)

    [now] = client.get(queue).json()["items"]
    assert now["answer"] == "No, never."
    approved = client.post(url, json={"updated_at": now["updated_at"]})
    assert (approved.status_code, approved.json()["status"]) == (200, "approved")


def test_the_response_and_the_rejected_requests(client: TestClient) -> None:
    message_id = ask(client, "u1")["message_id"]
    url, headers = f"/api/v1/messages/{message_id}/feedback", bearer(client, "u1")
    body = client.post(url, json={"rating": "down", "comment": " ভুল "}, headers=headers).json()
    assert body.pop("created_at")
    assert body == {"message_id": message_id, "rating": "down", "comment": "ভুল"}

    assert rate(client, message_id, "u2", rating="up") == 404
    assert rate(client, "missing", "u1", rating="up") == 404
    assert rate(client, message_id, "u1", rating="maybe") == 422
    assert rate(client, message_id, "u1", rating="up", user_id="u9") == 422
    assert rate(client, message_id, "u1", rating="up", comment="a" * 2001) == 422


async def test_learned_sql_reaches_the_sql_prompt(migrated_settings: Settings) -> None:
    """The real stores: an approved example is found by the search that SQL generation uses."""
    app = create_app(migrated_settings)
    async with app.router.lifespan_context(app):
        container: Container = app.state.container
        container.embedder = FakeEmbedder(dimension=migrated_settings.vector.dim)
        example = SQLExample(tenant_id="demo", question="Total orders", sql="SELECT 1")
        await container.knowledge_library.approve(example)
        vector = await container.embedder.embed_query("Total orders")
        hits = await container.vector_store.search_vector(
            vector, "demo", [KnowledgeKind.SQL_EXAMPLE], 5
        )
        assert [h.id for h in hits] == [example.id]
        context = await container.generate_sql.context("demo", "Total orders", {})
    assert [e.sql for e in context.examples] == ["SELECT 1"]
