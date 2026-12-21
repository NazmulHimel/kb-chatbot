"""Verified answers and SQL examples behind one interface, and their way into the index."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import structlog

from kbbot.application.retrieval.verified import verified_answer_record
from kbbot.application.sql.examples import sql_example_record
from kbbot.domain.models import KnowledgeKind, ReviewStatus, SQLExample, VerifiedAnswer, utcnow
from kbbot.domain.ports import EmbedderPort, KnowledgeRepository, VectorStorePort

log = structlog.get_logger(__name__)

LearnedItem = VerifiedAnswer | SQLExample


class KnowledgeLibrary:
    """Reads and saves learned items. Only approved ones are in the vector store."""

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

    async def items(
        self, tenant_id: str, kind: KnowledgeKind, status: ReviewStatus | None = None
    ) -> Sequence[LearnedItem]:
        if kind is KnowledgeKind.VERIFIED_ANSWER:
            return await self._knowledge.list_verified_answers(tenant_id, status=status)
        return await self._knowledge.list_sql_examples(tenant_id, status=status)

    async def approve(self, item: LearnedItem) -> LearnedItem:
        """Index the item, then mark it approved.

        In this order (ADR 0005) a crash in between leaves a vector of a pending item, which
        retrieval and SQL generation skip, and approving again repairs it.
        """
        (embedding,) = await self._embedder.embed_documents([item.question])
        approved: LearnedItem = replace(item, status=ReviewStatus.APPROVED, updated_at=utcnow())
        if isinstance(approved, VerifiedAnswer):
            approved = replace(approved, outdated=False)
            record = verified_answer_record(approved, embedding)
        else:
            record = sql_example_record(approved, embedding)
        await self._vectors.upsert([record])
        await self.save(approved)
        log.info("learning.approved", kind=str(record.kind), item_id=item.id, votes=item.approvals)
        return approved

    async def reject(self, item: LearnedItem) -> LearnedItem:
        """Take the item out of the index, then mark it rejected."""
        await self._vectors.delete_ids(item.tenant_id, [item.id])
        rejected: LearnedItem = replace(item, status=ReviewStatus.REJECTED, updated_at=utcnow())
        await self.save(rejected)
        log.info("learning.rejected", item_id=item.id, votes=item.approvals)
        return rejected

    async def send_back(self, item: VerifiedAnswer) -> None:
        """Take an outdated answer out of the index and put it into the review queue."""
        await self._vectors.delete_ids(item.tenant_id, [item.id])
        await self.save(
            replace(item, status=ReviewStatus.PENDING, outdated=True, updated_at=utcnow())
        )
        log.info("learning.outdated", item_id=item.id)
