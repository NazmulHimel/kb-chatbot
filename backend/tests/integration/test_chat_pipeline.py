"""The chat pipeline through the real container: SQLite, vector store and shop database.

Only the models are fakes. What the unit tests cannot show: metadata and citations survive
the app database, documents ingested for real are found and cited, the generated query runs
on the shop for the right tenant, and a follow-up reads its history back.
"""

import json
from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path

import pytest

from kbbot.application.chat.events import ChatEvent, Citations, Done, Meta, SqlBlock
from kbbot.application.ingestion.ingest_document import IngestRequest
from kbbot.core.config import Settings
from kbbot.core.container import Container, build_container
from kbbot.domain.models import Role, Source, SourceType, Tenant
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from tests.fakes import FakeEmbedder, FakeLLM

VOLUMES = {"demo": Volumes(30, 20, 120), "acme": Volumes(10, 10, 40)}


@pytest.fixture
async def container(migrated_settings: Settings, tmp_path: Path) -> AsyncIterator[Container]:
    shop = tmp_path / "chat-shop.db"
    seed_shop_database(shop, tenants=VOLUMES, today=date(2026, 12, 20))
    db = migrated_settings.db.model_copy(update={"shop_db_path": shop})
    built = await build_container(migrated_settings.model_copy(update={"db": db}))
    built.embedder = FakeEmbedder(dimension=migrated_settings.vector.dim)
    for tenant in VOLUMES:
        await built.tenants.add(Tenant(id=tenant, name=tenant))
    yield built
    await built.aclose()


async def ask(
    container: Container, *responses: str, question: str, **kwargs: str
) -> list[ChatEvent]:
    container.llm = FakeLLM(responses)
    tenant = kwargs.pop("tenant", "demo")
    return [e async for e in container.answer_question.execute(tenant, question, **kwargs)]


async def test_shop_answers_are_scoped_and_saved_and_follow_ups_see_them(
    container: Container,
) -> None:
    query = json.dumps({"sql": "SELECT COUNT(*) AS n FROM orders", "reasoning": "Counts."})
    for tenant, volume in VOLUMES.items():
        events = await ask(
            container, query, "Here you go [1].", question="Total number of orders", tenant=tenant
        )
        [block] = [e for e in events if isinstance(e, SqlBlock)]
        assert block.rows == ((volume.orders,),)

    events = await ask(container, query, "120 orders [1].", question="Total number of orders")
    meta, done = events[0], events[-1]
    assert isinstance(meta, Meta)
    assert isinstance(done, Done)
    saved = await container.conversations.get_message("demo", done.message_id)
    assert saved is not None
    assert (saved.content, saved.metadata["route"]) == ("120 orders [1].", "sql")
    assert saved.metadata["sql"] == "SELECT COUNT(*) AS n FROM orders"
    assert saved.metadata["usage"]["llm_calls"] == 2
    assert saved.citations[0].title == "Shop database"

    rewrite = json.dumps({"question": "Total number of orders"})
    again = {"question": "Again?", "conversation_id": meta.conversation_id}
    await ask(container, rewrite, query, "Same.", **again)
    llm = container.llm
    assert isinstance(llm, FakeLLM)
    assert "Customer: Total number of orders\nAssistant: 120 orders [1]." in llm.calls[0][1].content
    messages = await container.conversations.list_messages("demo", meta.conversation_id)
    assert [m.role for m in messages] == [Role.USER, Role.ASSISTANT] * 2


async def test_ingested_documents_are_found_and_cited(container: Container) -> None:
    source = Source(tenant_id="demo", type=SourceType.UPLOAD, name="uploads")
    await container.documents.save_source(source)
    await container.ingest_document.execute(
        IngestRequest(
            tenant_id="demo",
            source_id=source.id,
            uri="upload://returns.md",
            filename="returns.md",
            data=b"# Returns\n\nItems can be returned within 7 days of delivery.",
        )
    )
    route = json.dumps({"route": "rag", "reason": "policy"})
    events = await ask(container, route, "Within 7 days [1].", question="Can items be returned?")
    [citations] = [e for e in events if isinstance(e, Citations)]
    assert "7 days of delivery" in (citations.items[0].snippet or "")
    done = events[-1]
    assert isinstance(done, Done)
    saved = await container.conversations.get_message("demo", done.message_id)
    assert saved is not None
    assert saved.citations == citations.items
    assert saved.metadata["chunk_ids"] == [citations.items[0].chunk_id]
