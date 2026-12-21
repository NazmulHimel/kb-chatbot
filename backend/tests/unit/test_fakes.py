"""The fakes are used by every later unit test, so check they behave like the ports promise."""

import pytest
from pydantic import BaseModel

from kbbot.domain.models import (
    Chunk,
    Conversation,
    Document,
    Feedback,
    IngestionJob,
    JobStatus,
    KnowledgeKind,
    LLMMessage,
    Message,
    Rating,
    RetrievedChunk,
    ReviewStatus,
    Role,
    Source,
    SourceType,
    SQLResult,
    VectorRecord,
    VerifiedAnswer,
)
from tests.fakes import (
    FakeChunker,
    FakeEmbedder,
    FakeLLM,
    FakeParser,
    FakeReranker,
    FakeShopDatabase,
    FixedClock,
    InMemoryConversationRepository,
    InMemoryDocumentRepository,
    InMemoryFeedbackRepository,
    InMemoryJobQueue,
    InMemoryKnowledgeRepository,
    InMemoryVectorStore,
)


class Answer(BaseModel):
    route: str


async def test_fake_llm_complete_stream_and_json() -> None:
    llm = FakeLLM(["hello there", "a b c", '{"route": "sql"}'])
    prompt = [LLMMessage("user", "hi")]

    assert (await llm.complete(prompt)).text == "hello there"
    assert "".join([t async for t in llm.stream(prompt)]) == "a b c"
    assert (await llm.complete_json(prompt, Answer)).route == "sql"
    assert len(llm.calls) == 3


async def test_fake_embedder_similarity() -> None:
    embedder = FakeEmbedder(dimension=64)
    a, b, c = await embedder.embed_documents(["refund policy", "refund policy days", "shipping"])

    def dot(x: list[float], y: list[float]) -> float:
        return sum(i * j for i, j in zip(x, y, strict=True))

    assert dot(a, b) > dot(a, c)
    assert len(await embedder.embed_query("x")) == embedder.dimension


async def test_vector_store_tenant_isolation_and_delete() -> None:
    embedder = FakeEmbedder()
    store = InMemoryVectorStore()
    texts = {"c1": ("t1", "refund within 7 days"), "c2": ("t2", "refund within 7 days")}
    await store.upsert(
        [
            VectorRecord(
                id=rid,
                tenant_id=tenant,
                kind=KnowledgeKind.CHUNK,
                text=text,
                embedding=tuple(embedder.vector(text)),
                document_id="d1",
            )
            for rid, (tenant, text) in texts.items()
        ]
    )
    query = embedder.vector("refund")

    hits = await store.search_vector(query, "t1", [KnowledgeKind.CHUNK], 5)
    assert [h.id for h in hits] == ["c1"]
    assert [h.id for h in await store.search_keyword("refund", "t1", [KnowledgeKind.CHUNK], 5)] == [
        "c1"
    ]
    assert await store.search_vector(query, "t1", [KnowledgeKind.SCHEMA], 5) == []
    assert await store.delete_by_document("t1", "d1") == 1
    assert await store.delete_ids("t2", ["c2"]) == 1
    assert store.records == {}


async def test_reranker_orders_by_overlap() -> None:
    def candidate(text: str) -> RetrievedChunk:
        return RetrievedChunk.from_chunk(
            Chunk(tenant_id="t", document_id="d", text=text, position=0), score=0.0
        )

    ranked = await FakeReranker().rerank(
        "return policy", [candidate("shipping"), candidate("return policy")], top_n=1
    )
    assert [r.text for r in ranked] == ["return policy"]


async def test_document_repository_roundtrip() -> None:
    repo = InMemoryDocumentRepository()
    source = Source(tenant_id="t", type=SourceType.UPLOAD, name="faq.md")
    document = Document(
        tenant_id="t", source_id=source.id, title="FAQ", uri="faq.md", content_hash="h"
    )
    chunks = [
        Chunk(tenant_id="t", document_id=document.id, text=f"part {i}", position=i) for i in (1, 0)
    ]
    await repo.save_source(source)
    await repo.save_document(document)
    await repo.replace_chunks("t", document.id, chunks)

    assert await repo.get_source("other", source.id) is None
    assert await repo.list_sources("t") == [source]
    assert await repo.get_document_by_uri("t", "faq.md") == document
    assert await repo.list_documents("t", source_id=source.id) == [document]
    assert [c.position for c in await repo.list_chunks("t", document.id)] == [0, 1]
    assert len(await repo.get_chunks("t", [c.id for c in chunks])) == 2
    assert await repo.delete_document("t", document.id)
    assert not await repo.delete_document("t", document.id)
    assert repo.chunks == {}


async def test_conversation_and_feedback_repositories() -> None:
    conversations = InMemoryConversationRepository()
    conversation = Conversation(tenant_id="t")
    await conversations.save_conversation(conversation)
    for i in range(3):
        await conversations.add_message(
            Message(tenant_id="t", conversation_id=conversation.id, role=Role.USER, content=str(i))
        )
    recent = await conversations.list_messages("t", conversation.id, limit=2)
    assert [m.content for m in recent] == ["1", "2"]

    feedback = InMemoryFeedbackRepository()
    for user in ("u1", "u1", "u2"):
        await feedback.save(
            Feedback(
                tenant_id="t", message_id="m", rating=Rating.UP, user_id=user, knowledge_id="k"
            )
        )
    assert [f.user_id for f in await feedback.list_for_message("t", "m")] == ["u1", "u2"]
    assert len(await feedback.list_for_knowledge("t", "k")) == 2
    assert await feedback.list_for_knowledge("t", "other") == []


async def test_knowledge_repository_filters_by_status() -> None:
    repo = InMemoryKnowledgeRepository()
    pending = VerifiedAnswer(tenant_id="t", question="q", answer="a")
    approved = VerifiedAnswer(
        tenant_id="t", question="q2", answer="a2", status=ReviewStatus.APPROVED
    )
    await repo.save_verified_answer(pending)
    await repo.save_verified_answer(approved)
    assert await repo.list_verified_answers("t", status=ReviewStatus.APPROVED) == [approved]
    assert len(await repo.list_verified_answers("t")) == 2
    batch = await repo.get_verified_answers("t", [approved.id, "missing", approved.id])
    assert batch == [approved]
    assert await repo.get_verified_answers("other", [approved.id]) == []


async def test_shop_database_scripted_results() -> None:
    shop = FakeShopDatabase(results=[SQLResult(columns=("n",), rows=((3,),)), RuntimeError("x")])
    assert (await shop.execute_readonly("SELECT 1")).rows == ((3,),)
    with pytest.raises(RuntimeError):
        await shop.execute_readonly("SELECT 2")
    assert shop.executed == ["SELECT 1", "SELECT 2"]


async def test_parser_and_chunker() -> None:
    parsed = await FakeParser().parse(b"# Returns\n\nWithin 7 days.\n\nKeep the receipt.", "r.md")
    assert parsed.title == "Returns"
    assert [c.text for c in FakeChunker().chunk(parsed)][1:] == [
        "Within 7 days.",
        "Keep the receipt.",
    ]


async def test_job_queue_runs_handler_and_records_failure() -> None:
    async def ok(job: IngestionJob, payload: object) -> IngestionJob:
        from dataclasses import replace

        return replace(job, status=JobStatus.SUCCEEDED)

    async def boom(job: IngestionJob, payload: object) -> IngestionJob:
        raise ValueError("bad file")

    queue = InMemoryJobQueue({"ok": ok, "boom": boom})
    good = await queue.enqueue(tenant_id="t", kind="ok", payload={})
    bad = await queue.enqueue(tenant_id="t", kind="boom", payload={})

    assert (await queue.get("t", good.id)).status is JobStatus.SUCCEEDED  # type: ignore[union-attr]
    failed = await queue.get("t", bad.id)
    assert failed is not None
    assert failed.error == "bad file"
    assert await queue.get("other", good.id) is None


def test_fixed_clock() -> None:
    clock = FixedClock()
    start = clock.now()
    clock.advance(hours=1)
    assert (clock.now() - start).total_seconds() == 3600
