import asyncio
from collections.abc import Sequence
from dataclasses import replace

import pytest
from structlog.testing import CapturedCall, CapturingLogger

from kbbot.application.retrieval import retrieve as retrieve_module
from kbbot.application.retrieval.fusion import reciprocal_rank_fusion
from kbbot.application.retrieval.retrieve import Retrieve
from kbbot.application.retrieval.verified import (
    retrieved_verified_answer,
    verified_answer_record,
    verified_answer_text,
)
from kbbot.core.errors import ServiceUnavailable
from kbbot.domain.models import (
    Chunk,
    Document,
    KnowledgeKind,
    RetrievedChunk,
    ReviewStatus,
    VectorHit,
    VectorRecord,
    VerifiedAnswer,
    freeze,
)
from kbbot.infrastructure.rerank.bge_reranker import NoOpReranker
from tests.fakes import (
    FakeEmbedder,
    FakeReranker,
    InMemoryDocumentRepository,
    InMemoryKnowledgeRepository,
    InMemoryVectorStore,
)

TENANT = "demo"


class Env:
    """A tenant knowledge base on fakes: chunk rows + vectors + verified answers."""

    def __init__(self) -> None:
        self.embedder = FakeEmbedder(dimension=256)  # few hash collisions
        self.vectors = InMemoryVectorStore()
        self.documents = InMemoryDocumentRepository()
        self.knowledge = InMemoryKnowledgeRepository()

    def retrieve(self, **kwargs: object) -> Retrieve:
        options: dict[str, object] = {"reranker": NoOpReranker(), **kwargs}
        return Retrieve(
            embedder=self.embedder,
            vectors=self.vectors,
            documents=self.documents,
            knowledge=self.knowledge,
            **options,  # type: ignore[arg-type]
        )

    async def add_chunk(
        self, text: str, *, tenant: str = TENANT, title: str = "Help", with_row: bool = True
    ) -> Chunk:
        document = Document(
            tenant_id=tenant,
            source_id="src",
            title=title,
            uri=f"https://shop.example/{title.lower().replace(' ', '-')}",
            content_hash="h",
        )
        chunk = Chunk(
            tenant_id=tenant,
            document_id=document.id,
            text=text,
            position=0,
            metadata=freeze({"heading_path": [title]}),
        )
        if with_row:
            await self.documents.save_document_with_chunks(document, [chunk])
        await self.vectors.upsert(
            [
                VectorRecord(
                    id=chunk.id,
                    tenant_id=tenant,
                    kind=KnowledgeKind.CHUNK,
                    text=text,
                    embedding=tuple(self.embedder.vector(text)),
                    document_id=document.id,
                    metadata=freeze({"title": title, "uri": document.uri}),
                )
            ]
        )
        return chunk

    async def add_verified(
        self,
        question: str,
        answer: str,
        *,
        tenant: str = TENANT,
        status: ReviewStatus | None = ReviewStatus.APPROVED,
    ) -> str:
        """Index an answer; ``status=None`` leaves no app DB row (an orphan vector)."""
        item = VerifiedAnswer(
            tenant_id=tenant,
            question=question,
            answer=answer,
            status=status or ReviewStatus.APPROVED,
        )
        if status is not None:
            await self.knowledge.save_verified_answer(item)
        await self.vectors.upsert([verified_answer_record(item, self.embedder.vector(question))])
        return item.id


class ScriptedStore(InMemoryVectorStore):
    """Returns fixed rankings (by id) so fusion order can be checked exactly."""

    def __init__(self, vector: Sequence[str], keyword: Sequence[str]) -> None:
        super().__init__()
        self.vector_ids, self.keyword_ids = list(vector), list(keyword)

    def _ranked(self, ids: list[str]) -> list[VectorHit]:
        return [self._hit(self.records[i], 1.0 - n / 100) for n, i in enumerate(ids)]

    async def search_vector(
        self, query_vec: Sequence[float], tenant_id: str, kinds: Sequence[KnowledgeKind], k: int
    ) -> list[VectorHit]:
        return self._ranked(self.vector_ids)[:k]

    async def search_keyword(
        self, query: str, tenant_id: str, kinds: Sequence[KnowledgeKind], k: int
    ) -> list[VectorHit]:
        return self._ranked(self.keyword_ids)[:k]


# --------------------------------------------------------------------------- fusion


async def test_results_follow_reciprocal_rank_fusion() -> None:
    env = Env()
    a, b, c, d = [await env.add_chunk(f"text {n}") for n in "abcd"]
    store = ScriptedStore(vector=[a.id, b.id, c.id], keyword=[c.id, d.id])
    store.records = env.vectors.records
    env.vectors = store

    results = await env.retrieve(rerank_top_n=10).execute(TENANT, "anything")

    expected = reciprocal_rank_fusion(
        [store._ranked(store.vector_ids), store._ranked(store.keyword_ids)]
    )
    assert [r.id for r in results] == [c.id, a.id, b.id, d.id] == [f.id for f in expected]
    assert [r.score for r in results] == [f.score for f in expected]


async def test_hybrid_search_finds_by_meaning_or_by_keyword_and_keeps_citations() -> None:
    env = Env()
    refund = await env.add_chunk("Refunds reach your card within 7 days.", title="Refund policy")
    await env.add_chunk("We ship to every district in Bangladesh.", title="Shipping")

    (top, *_) = await env.retrieve().execute(TENANT, "  When do refunds reach my card?  ")

    assert top.id == refund.id
    assert top.kind is KnowledgeKind.CHUNK
    assert top.text == refund.text  # from the app DB row
    assert top.document_id == refund.document_id
    assert (top.title, top.uri) == ("Refund policy", "https://shop.example/refund-policy")
    assert list(top.metadata["heading_path"]) == ["Refund policy"]
    assert not top.from_verified


async def test_the_reranker_orders_the_fused_candidates_and_caps_them() -> None:
    env = Env()
    await env.add_chunk("cash on delivery is available")
    best = await env.add_chunk("cash on delivery fee is 50 taka for cash on delivery orders")
    await env.add_chunk("delivery takes three days")

    results = await env.retrieve(reranker=FakeReranker(), rerank_top_n=2).execute(
        TENANT, "cash on delivery fee"
    )
    assert len(results) == 2
    assert results[0].id == best.id
    assert results[0].score == 4.0  # the re-ranker's score (word overlap in the fake)


async def test_top_n_argument_overrides_the_default() -> None:
    env = Env()
    for n in range(4):
        await env.add_chunk(f"return policy part {n}")
    assert len(await env.retrieve(rerank_top_n=3).execute(TENANT, "return policy")) == 3
    assert len(await env.retrieve().execute(TENANT, "return policy", top_n=1)) == 1


# --------------------------------------------------------------------------- isolation


async def test_tenants_only_see_their_own_knowledge() -> None:
    env = Env()
    ours = await env.add_chunk("Returns are accepted within 7 days.", tenant="acme")
    await env.add_chunk("Returns are accepted within 7 days.", tenant=TENANT)
    await env.add_verified("Can I return an item?", "Yes, within 7 days.", tenant=TENANT)

    results = await env.retrieve().execute("acme", "Can I return an item?")

    assert [r.id for r in results] == [ours.id]


async def test_a_hit_from_another_tenant_is_dropped_even_if_the_store_leaks_it() -> None:
    env = Env()
    foreign = await env.add_chunk("secret acme pricing", tenant="acme")
    store = ScriptedStore(vector=[foreign.id], keyword=[foreign.id])  # ignores the tenant
    store.records = env.vectors.records
    env.vectors = store

    assert await env.retrieve().execute(TENANT, "pricing") == []


# --------------------------------------------------------------------------- stale hits


async def test_vectors_without_a_chunk_row_are_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    """ADR 0005: vectors can outlive their rows after a failed clean-up."""
    env = Env()
    live = await env.add_chunk("Exchange within 7 days.")
    await env.add_chunk("Exchange within 30 days (old version).", with_row=False)
    # The module logger may be cached by an earlier configure_logging(): replace it directly.
    logger = CapturingLogger()
    monkeypatch.setattr(retrieve_module, "log", logger)

    results = await env.retrieve().execute(TENANT, "exchange within days")

    assert [r.id for r in results] == [live.id]
    assert CapturedCall("warning", ("retrieve.stale_hits_dropped",), {"count": 1}) in logger.calls


@pytest.mark.parametrize("status", [ReviewStatus.PENDING, ReviewStatus.REJECTED, None])
async def test_only_approved_verified_answers_are_served(status: ReviewStatus | None) -> None:
    """Approval and the vector are two writes in two files: a vector can run ahead of the DB."""
    env = Env()
    await env.add_verified("How do I pay?", "By bKash.", status=status)
    assert await env.retrieve().execute(TENANT, "How do I pay?") == []


async def test_verified_answers_are_read_from_the_app_db_not_the_vector() -> None:
    env = Env()
    answer_id = await env.add_verified("How do I pay?", "Old answer.")
    stored = env.knowledge.answers[answer_id]
    env.knowledge.answers[answer_id] = replace(stored, answer="Edited by an admin.")

    (first,) = await env.retrieve().execute(TENANT, "How do I pay?")
    assert first.from_verified
    assert first.text.endswith("Answer: Edited by an admin.")


async def test_a_foreign_verified_answer_is_dropped_even_if_the_store_leaks_it() -> None:
    env = Env()
    foreign = await env.add_verified("How do I pay?", "Acme only.", tenant="acme")
    store = ScriptedStore(vector=[foreign], keyword=[foreign])  # ignores the tenant
    store.records = env.vectors.records
    env.vectors = store
    assert await env.retrieve().execute(TENANT, "How do I pay?") == []


# --------------------------------------------------------------------------- verified answers


async def test_a_close_verified_answer_comes_first() -> None:
    env = Env()
    for n in range(3):
        await env.add_chunk(f"Damaged items can be returned, note {n}.")
    answer_id = await env.add_verified(
        "How do I return a damaged item?", "Send a photo to support; we replace it for free."
    )

    results = await env.retrieve(rerank_top_n=3).execute(TENANT, "how do I return a damaged item")

    first, *rest = results
    assert first.id == answer_id
    assert first.from_verified
    assert first.kind is KnowledgeKind.VERIFIED_ANSWER
    assert first.score == pytest.approx(1.0)  # raw cosine, not the fused score
    assert first.title == "How do I return a damaged item?"
    assert first.text == verified_answer_text(
        "How do I return a damaged item?", "Send a photo to support; we replace it for free."
    )
    assert len(rest) == 2  # one slot went to the verified answer
    assert answer_id not in {r.id for r in rest}
    assert not any(r.from_verified for r in rest)


async def test_a_loosely_related_verified_answer_is_only_a_normal_candidate() -> None:
    env = Env()
    await env.add_chunk("Our return policy covers electronics for 7 days.")
    answer_id = await env.add_verified("How do I return a damaged item?", "Send us a photo.")

    results = await env.retrieve(rerank_top_n=5).execute(
        TENANT, "return policy for damaged electronics"
    )

    assert not any(r.from_verified for r in results)
    assert answer_id in {r.id for r in results}  # still usable as context


async def test_the_threshold_uses_the_raw_cosine_even_behind_a_closer_chunk() -> None:
    env = Env()
    question = "How long does delivery take?"
    await env.add_chunk(question)  # a chunk that repeats the question exactly: cosine 1.0
    answer_id = await env.add_verified("How long does delivery take to Sylhet?", "2-3 days.")

    strict = await env.retrieve(verified_threshold=0.99).execute(TENANT, question)
    loose = await env.retrieve(verified_threshold=0.8).execute(TENANT, question)

    assert not strict[0].from_verified
    assert loose[0].id == answer_id
    assert loose[0].from_verified


async def test_a_verified_answer_with_top_n_one_returns_only_it() -> None:
    env = Env()
    await env.add_chunk("Delivery takes 2 days in Dhaka.")
    answer_id = await env.add_verified("How long is delivery in Dhaka?", "2 days.")
    results = await env.retrieve().execute(TENANT, "How long is delivery in Dhaka?", top_n=1)
    assert [r.id for r in results] == [answer_id]


# --------------------------------------------------------------------------- edges


class CountingReranker(NoOpReranker):
    def __init__(self) -> None:
        self.calls = 0

    async def rerank(
        self, query: str, candidates: Sequence[RetrievedChunk], top_n: int
    ) -> list[RetrievedChunk]:
        self.calls += 1
        return await super().rerank(query, candidates, top_n)


async def test_blank_questions_and_empty_knowledge_return_nothing() -> None:
    env = Env()
    reranker = CountingReranker()
    retrieve = env.retrieve(reranker=reranker)

    assert await retrieve.execute(TENANT, "   ") == []
    assert env.embedder.calls == 0
    assert await retrieve.execute(TENANT, "anything at all") == []
    assert await retrieve.execute(TENANT, "anything", top_n=0) == []
    assert reranker.calls == 0  # nothing to re-rank


def test_invalid_settings_are_rejected() -> None:
    with pytest.raises(ValueError, match="must be > 0"):
        Env().retrieve(top_k=0)


class BrokenEmbedder(FakeEmbedder):
    async def embed_query(self, text: str) -> list[float]:
        raise ServiceUnavailable("The local models are not installed.")


class HangingKeywordStore(InMemoryVectorStore):
    def __init__(self) -> None:
        super().__init__()
        self.cancelled = False

    async def search_keyword(
        self, query: str, tenant_id: str, kinds: Sequence[KnowledgeKind], k: int
    ) -> list[VectorHit]:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return []


async def test_a_search_failure_keeps_its_domain_error_and_cancels_the_other_search() -> None:
    env = Env()
    env.embedder = BrokenEmbedder(dimension=256)
    store = HangingKeywordStore()
    env.vectors = store

    with pytest.raises(ServiceUnavailable, match="not installed"):
        await asyncio.wait_for(env.retrieve().execute(TENANT, "refund"), timeout=2)
    assert store.cancelled


class HandshakeEmbedder(FakeEmbedder):
    """Finishes only after keyword search has started: deadlocks if run one after the other."""

    def __init__(self, started: asyncio.Event) -> None:
        super().__init__(dimension=256)
        self.started = started

    async def embed_query(self, text: str) -> list[float]:
        await self.started.wait()
        return await super().embed_query(text)


class SignallingStore(InMemoryVectorStore):
    def __init__(self, started: asyncio.Event) -> None:
        super().__init__()
        self.started = started

    async def search_keyword(
        self, query: str, tenant_id: str, kinds: Sequence[KnowledgeKind], k: int
    ) -> list[VectorHit]:
        self.started.set()
        return await super().search_keyword(query, tenant_id, kinds, k)


async def test_embedding_and_keyword_search_run_concurrently() -> None:
    started = asyncio.Event()
    env = Env()
    env.embedder = HandshakeEmbedder(started)
    env.vectors = SignallingStore(started)
    assert await asyncio.wait_for(env.retrieve().execute(TENANT, "refund"), timeout=2) == []


# --------------------------------------------------------------------------- record format


def test_verified_answer_record_roundtrip() -> None:
    item = VerifiedAnswer(tenant_id=TENANT, question="Can I pay by bKash?", answer="Yes.")
    record = verified_answer_record(item, [1.0, 0.0])
    assert (record.id, record.tenant_id, record.kind) == (
        item.id,
        TENANT,
        KnowledgeKind.VERIFIED_ANSWER,
    )
    assert record.text == "Can I pay by bKash?"  # the question is what gets searched
    assert record.document_id is None
    result = retrieved_verified_answer(item, score=0.9)
    assert (result.id, result.kind, result.score) == (item.id, KnowledgeKind.VERIFIED_ANSWER, 0.9)
    assert result.text == "Question: Can I pay by bKash?\nAnswer: Yes."
    assert result.title == "Can I pay by bKash?"
    assert result.document_id is None
