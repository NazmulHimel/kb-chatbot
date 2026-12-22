"""Re-sync through the real app: changed, deleted and vanished pages, learned answers, schedule."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import pytest
import structlog
from fastapi.testclient import TestClient

from kbbot.application.learning.resync import Resync
from kbbot.core import container as container_module
from kbbot.core.config import JobSettings, Settings
from kbbot.core.container import Container
from kbbot.domain.models import KnowledgeKind
from kbbot.infrastructure.jobs import scheduler as scheduler_module
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from kbbot.main import create_app
from tests.fakes import FakeEmbedder, FakeLLM, FakeWebFetcher
from tests.helpers import bearer, sign_in

URL = "https://shop.example/help/returns"
PAGE = (
    "<html><head><title>Returns</title></head><body><main><h1>Returns</h1>"
    "<h2>Window</h2><p>Items can be returned in 7 days.</p>"
    "<h2>Address</h2><p>Send parcels to Dhaka.</p></main></body></html>"
)
QUESTION = "Can items be returned?"
ROUTE = json.dumps({"route": "rag", "reason": "policy"})


def container_of(client: TestClient) -> Container:
    return client.app.state.container  # type: ignore[attr-defined,no-any-return]


def call(client: TestClient, function: Any, *args: Any) -> Any:
    return client.portal.call(function, *args)  # type: ignore[union-attr]


def use_fakes(client: TestClient) -> FakeWebFetcher:
    container = container_of(client)
    call(client, container.fetcher.aclose)  # type: ignore[attr-defined]
    container.embedder = FakeEmbedder(dimension=container.settings.vector.dim)
    fetcher = FakeWebFetcher()
    fetcher.page(URL, PAGE)
    container.fetcher = fetcher
    return fetcher


@pytest.fixture
def client(migrated_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(migrated_settings)) as client:
        sign_in(client)
        use_fakes(client)
        client.post("/api/v1/sources/url", json={"url": URL})
        call(client, container_of(client).job_queue.join)
        yield client


def pages(client: TestClient) -> FakeWebFetcher:
    fetcher = container_of(client).fetcher
    assert isinstance(fetcher, FakeWebFetcher)
    return fetcher


def resync(client: TestClient) -> dict[str, dict[str, Any]]:
    """The finished jobs by kind."""
    response = client.post("/api/v1/admin/resync")
    assert response.status_code == 202
    call(client, container_of(client).job_queue.join)
    ids = [j["id"] for j in response.json()["items"]]
    return {j["kind"]: j for j in (client.get(f"/api/v1/jobs/{i}").json() for i in ids)}


def documents(client: TestClient) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = client.get("/api/v1/documents").json()["items"]
    return items


def ask_and_like(client: TestClient, user: str, reply: str, source: str = "[1]") -> str:
    """Returns the prompt the answer was written from."""
    llm = FakeLLM([ROUTE, f"{reply} {source}."])
    container_of(client).llm = llm
    headers = bearer(client, user)
    text = client.post("/api/v1/chat", json={"question": QUESTION}, headers=headers).text
    message_id = json.loads(text.split("\n")[1].removeprefix("data: "))["message_id"]
    url = f"/api/v1/messages/{message_id}/feedback"
    assert client.post(url, json={"rating": "up"}, headers=headers).is_success
    return llm.calls[-1][1].content


def answer(client: TestClient) -> dict[str, Any]:
    [item] = client.get("/api/v1/admin/verified-answers").json()["items"]
    assert isinstance(item, dict)
    return item


def test_pages_and_schema_are_checked(client: TestClient) -> None:
    counts = resync(client)["resync_urls"]["counts"]
    assert (counts["documents_seen"], counts["documents_skipped"]) == (1, 1)

    pages(client).page(URL, PAGE.replace("7 days", "14 days"))
    shop = container_of(client).settings.db.shop_db_path
    seed_shop_database(shop, tenants={"demo": Volumes(5, 5, 10)}, today=date(2026, 12, 20))
    jobs = resync(client)
    assert jobs["resync_urls"]["counts"]["documents_ingested"] == 1
    assert jobs["index_schema"]["status"] == "succeeded"
    store = container_of(client).vector_store
    assert len(call(client, store.list_ids, "demo", KnowledgeKind.SCHEMA)) == 8
    hits = call(client, store.search_keyword, "returned days", "demo", [KnowledgeKind.CHUNK], 5)
    assert any("14 days" in h.text for h in hits)
    assert not any("7 days" in h.text for h in hits)


def test_a_deleted_page_stays_deleted_and_a_vanished_one_comes_back(client: TestClient) -> None:
    page = pages(client).pages.pop(URL)
    job = resync(client)["resync_urls"]
    assert (job["status"], documents(client)) == ("failed", [])
    assert "404" in job["error"]
    pages(client).pages[URL] = page
    resync(client)
    [document] = documents(client)

    assert client.delete(f"/api/v1/documents/{document['id']}").status_code == 204
    assert client.get("/api/v1/sources").json()["items"] == []
    assert resync(client) == {}
    assert documents(client) == []


def test_answers_learned_from_a_page_follow_its_changes(client: TestClient) -> None:
    prompt = ask_and_like(client, "u1", "In 7 days")
    index = 1 if prompt.index("7 days") < prompt.index("Dhaka") else 2
    for user in ("u2", "u3"):
        ask_and_like(client, user, "In 7 days", f"[{index}]")
    # The first vote may have cited the other passage; the item follows the newest answer.
    assert (answer(client)["status"], answer(client)["outdated"]) == ("approved", False)

    pages(client).page(URL, PAGE.replace("Dhaka", "Khulna"))  # not the cited passage
    resync(client)
    assert answer(client)["status"] == "approved"

    pages(client).page(URL, PAGE.replace("Dhaka", "Khulna").replace("7 days", "14 days"))
    resync(client)
    item = answer(client)
    assert (item["status"], item["outdated"], item["answer"]) == ("pending", True, "In 7 days.")
    prompt = ask_and_like(client, "u4", "In 14 days")
    assert "14 days" in prompt
    assert "In 7 days." not in prompt  # the old answer is not used any more


def test_answers_learned_from_a_deleted_page_are_not_used_any_more(client: TestClient) -> None:
    for user in ("u1", "u2", "u3"):
        ask_and_like(client, user, "In 7 days", "[1][2]")
    assert answer(client)["status"] == "approved"
    [document] = documents(client)
    assert client.delete(f"/api/v1/documents/{document['id']}").status_code == 204
    item = answer(client)
    assert (item["status"], item["outdated"]) == ("pending", True)
    store = container_of(client).vector_store
    assert call(client, store.list_ids, "demo", KnowledgeKind.VERIFIED_ANSWER) == []


def test_the_schedule_runs_in_the_app(
    migrated_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(container_module, "FIRST_RESYNC_AFTER", timedelta(seconds=0.5))
    settings = migrated_settings.model_copy(update={"jobs": JobSettings(scheduler_enabled=True)})
    with TestClient(create_app(settings)) as client:
        sign_in(client)
        fetcher = use_fakes(client)
        client.post("/api/v1/sources/url", json={"url": URL})
        deadline = time.monotonic() + 10
        while not any(
            j["kind"] == "resync_urls" and j["finished"]
            for j in client.get("/api/v1/jobs").json()["items"]
        ):
            assert time.monotonic() < deadline
            time.sleep(0.05)
        assert fetcher.fetched == [URL, URL]


def test_no_schedule_when_it_is_turned_off(client: TestClient) -> None:
    assert not container_of(client).scheduler._scheduler.running


def test_the_schedule_waits_for_the_migrations(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(self: Resync) -> None:
        raise AssertionError("the database is not ready")

    monkeypatch.setattr(Resync, "all_urls", fail)
    monkeypatch.setattr(Resync, "all_schemas", fail)
    log = structlog.testing.CapturingLogger()
    monkeypatch.setattr(container_module, "log", log)
    monkeypatch.setattr(scheduler_module, "log", log)
    settings = settings.model_copy(update={"jobs": JobSettings(scheduler_enabled=True)})
    with TestClient(create_app(settings)) as client:
        sign_in(client)
        for job in container_of(client).scheduler._scheduler.get_jobs():
            call(client, job.func)
    events = [c.args[0] for c in log.calls]
    assert events.count("schedule.skipped") == 2
    assert "schedule.failed" not in events
