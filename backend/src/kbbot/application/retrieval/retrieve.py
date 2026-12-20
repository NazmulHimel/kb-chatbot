"""Hybrid retrieval: vector + keyword search, rank fusion, re-ranking, verified answers.

1. Embed the question and run vector search; run keyword (BM25) search at the same time.
   Both search chunks and verified answers, ``top_k`` each, for the tenant only.
2. Fuse the two rankings with Reciprocal Rank Fusion and keep the best ``top_k``.
3. Resolve chunk hits against the app database. Hits whose chunk no longer exists are
   dropped: vectors live in a second SQLite file and can outlive their rows after a failed
   clean-up (ADR 0005).
4. Re-rank to ``rerank_top_n``.
5. If the closest verified answer is at least ``verified_threshold`` similar to the question
   (raw cosine from vector search, not the fused score), it goes first with
   ``from_verified=True``; the remaining slots are the re-ranked results.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace

import structlog

from kbbot.application.retrieval.fusion import FusedHit, reciprocal_rank_fusion
from kbbot.application.retrieval.verified import retrieved_verified_answer
from kbbot.core.logging import log_step
from kbbot.domain.models import Chunk, KnowledgeKind, RetrievedChunk, VectorHit
from kbbot.domain.ports import DocumentRepository, EmbedderPort, RerankerPort, VectorStorePort

log = structlog.get_logger(__name__)

SEARCH_KINDS = (KnowledgeKind.CHUNK, KnowledgeKind.VERIFIED_ANSWER)


class Retrieve:
    """Find the knowledge items that best answer a question, best first."""

    def __init__(
        self,
        *,
        embedder: EmbedderPort,
        vectors: VectorStorePort,
        documents: DocumentRepository,
        reranker: RerankerPort,
        top_k: int = 30,
        rerank_top_n: int = 5,
        rrf_k: int = 60,
        verified_threshold: float = 0.85,
    ) -> None:
        if top_k <= 0 or rerank_top_n <= 0:
            raise ValueError("top_k and rerank_top_n must be > 0")
        self._embedder = embedder
        self._vectors = vectors
        self._documents = documents
        self._reranker = reranker
        self._top_k = top_k
        self._top_n = rerank_top_n
        self._rrf_k = rrf_k
        self._verified_threshold = verified_threshold

    async def execute(
        self, tenant_id: str, question: str, *, top_n: int | None = None
    ) -> list[RetrievedChunk]:
        """At most ``top_n`` (default ``rerank_top_n``) items; empty for a blank question.

        A ``from_verified`` item's ``score`` is its cosine similarity; the others carry the
        re-ranker's score (or the fused score when re-ranking is off).
        """
        query = question.strip()
        limit = self._top_n if top_n is None else top_n
        if not query or limit <= 0:
            return []

        vector_hits, keyword_hits = await self._search(tenant_id, query)

        with log_step("retrieve.fuse"):
            # Vector first: it wins ties (its ranking is the more reliable one).
            fused = reciprocal_rank_fusion(
                [vector_hits, keyword_hits], k=self._rrf_k, limit=self._top_k
            )
        with log_step("retrieve.resolve"):
            candidates = await self._resolve(tenant_id, fused)

        verified = self._verified(vector_hits)
        if verified is not None:
            candidates = [c for c in candidates if c.id != verified.id]
        slots = limit - (verified is not None)
        ranked: list[RetrievedChunk] = []
        if candidates and slots > 0:
            with log_step("retrieve.rerank", candidates=len(candidates)):
                ranked = await self._reranker.rerank(query, candidates, slots)
        results = [verified, *ranked] if verified is not None else ranked

        log.info(
            "retrieve.done",
            vector_hits=len(vector_hits),
            keyword_hits=len(keyword_hits),
            candidates=len(candidates),
            results=len(results),
            from_verified=verified is not None,
        )
        return results

    # ------------------------------------------------------------------ search

    async def _search(self, tenant_id: str, query: str) -> tuple[list[VectorHit], list[VectorHit]]:
        """Both searches at once; if one fails the other is cancelled."""
        try:
            async with asyncio.TaskGroup() as group:
                vector = group.create_task(self._search_vector(tenant_id, query))
                keyword = group.create_task(self._search_keyword(tenant_id, query))
        except ExceptionGroup as errors:
            # Re-raise the original error so domain errors keep their HTTP mapping
            # (e.g. a missing embedding model is a 503 with an install hint, not a 500).
            raise errors.exceptions[0] from None
        return vector.result(), keyword.result()

    async def _search_vector(self, tenant_id: str, query: str) -> list[VectorHit]:
        with log_step("retrieve.embed"):
            query_vec = await self._embedder.embed_query(query)
        with log_step("retrieve.vector_search"):
            return await self._vectors.search_vector(
                query_vec, tenant_id, SEARCH_KINDS, self._top_k
            )

    async def _search_keyword(self, tenant_id: str, query: str) -> list[VectorHit]:
        with log_step("retrieve.keyword_search"):
            return await self._vectors.search_keyword(query, tenant_id, SEARCH_KINDS, self._top_k)

    # ------------------------------------------------------------------ results

    async def _resolve(self, tenant_id: str, fused: Sequence[FusedHit]) -> list[RetrievedChunk]:
        """Fused hits → results, in order; stale or malformed hits are dropped."""
        chunk_ids = [f.id for f in fused if f.hit.kind is KnowledgeKind.CHUNK]
        chunks = (
            {c.id: c for c in await self._documents.get_chunks(tenant_id, chunk_ids)}
            if chunk_ids
            else {}
        )
        results: list[RetrievedChunk] = []
        for item in fused:
            result = self._result(item, chunks)
            if result is not None:
                results.append(result)
        if dropped := len(fused) - len(results):
            log.warning("retrieve.stale_hits_dropped", count=dropped)
        return results

    @staticmethod
    def _result(item: FusedHit, chunks: dict[str, Chunk]) -> RetrievedChunk | None:
        hit = item.hit
        if hit.kind is KnowledgeKind.VERIFIED_ANSWER:
            return retrieved_verified_answer(hit, score=item.score)
        chunk = chunks.get(item.id) if hit.kind is KnowledgeKind.CHUNK else None
        if chunk is None:
            return None
        return RetrievedChunk.from_chunk(
            chunk,
            score=item.score,
            title=_text(hit.metadata.get("title")),
            uri=_text(hit.metadata.get("uri")),
        )

    def _verified(self, vector_hits: Sequence[VectorHit]) -> RetrievedChunk | None:
        """The most similar verified answer, if it clears the threshold."""
        for hit in vector_hits:  # best first, so the first one below the bar ends the search
            if hit.score < self._verified_threshold:
                return None
            if hit.kind is KnowledgeKind.VERIFIED_ANSWER:
                result = retrieved_verified_answer(hit, score=hit.score)
                if result is not None:
                    return replace(result, from_verified=True)
        return None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
