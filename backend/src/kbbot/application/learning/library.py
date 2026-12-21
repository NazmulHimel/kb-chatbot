"""Verified answers and SQL examples behind one interface, and their way into the index."""

from __future__ import annotations

from dataclasses import replace

import structlog

from kbbot.application.retrieval.verified import verified_answer_record
from kbbot.application.sql.examples import sql_example_record
from kbbot.domain.models import KnowledgeKind, ReviewStatus, SQLExample, VerifiedAnswer, utcnow
from kbbot.domain.ports import EmbedderPort, KnowledgeRepository, VectorStorePort

log = structlog.get_logger(__name__)

LearnedItem = VerifiedAnswer | SQLExample


class KnowledgeLibrary:
    """Reads, saves and approves learned items. Only approval writes to the vector store."""

    def __init__(
        self, *, knowledge: KnowledgeRepository, embedder: EmbedderPort, vectors: VectorStorePort
    ) -> None:
        self._knowledge = knowledge
        self._embedder = embedder
        self._vectors = vectors

    async def get(self, tenant_id: str, kind: KnowledgeKind, item_id: str) -> LearnedItem | None:
        if kind is KnowledgeKind.VERIFIED_ANSWER:
            return await self._knowledge.get_verified_answer(tenant_id, item_id)
        return await self._knowledge.get_sql_example(tenant_id, item_id)

    async def save(self, item: LearnedItem) -> None:
        if isinstance(item, VerifiedAnswer):
            await self._knowledge.save_verified_answer(item)
        else:
            await self._knowledge.save_sql_example(item)

    async def sql_examples(self, tenant_id: str) -> list[SQLExample]:
        return await self._knowledge.list_sql_examples(tenant_id)

    async def approve(self, item: LearnedItem) -> LearnedItem:
        """Index the item, then mark it approved.

        In this order (ADR 0005) a crash in between leaves a vector of a pending item, which
        retrieval and SQL generation skip, and approving again repairs it.
        """
        (embedding,) = await self._embedder.embed_documents([item.question])
        approved: LearnedItem = replace(item, status=ReviewStatus.APPROVED, updated_at=utcnow())
        if isinstance(approved, VerifiedAnswer):
            record = verified_answer_record(approved, embedding)
        else:
            record = sql_example_record(approved, embedding)
        await self._vectors.upsert([record])
        await self.save(approved)
        log.info("learning.approved", kind=str(record.kind), item_id=item.id, votes=item.approvals)
        return approved
