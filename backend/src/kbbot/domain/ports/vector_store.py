"""Vector + keyword search port."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from kbbot.domain.models import KnowledgeKind, VectorHit, VectorRecord


class VectorStorePort(Protocol):
    """Stores embeddings and full text for hybrid (KNN + BM25) search, per tenant."""

    async def upsert(self, records: Sequence[VectorRecord]) -> None:
        """Insert or replace records (by ``id``) atomically."""
        ...

    async def delete_by_document(
        self, tenant_id: str, document_id: str, *, keep_ids: Sequence[str] = ()
    ) -> int:
        """Delete the records of a document except ``keep_ids``; return how many were removed."""
        ...

    async def delete_ids(self, tenant_id: str, ids: Sequence[str]) -> int:
        """Delete records by id; return how many were removed."""
        ...

    async def list_ids(self, tenant_id: str, kind: KnowledgeKind) -> list[str]:
        """Ids of the tenant's records of one kind, sorted (to prune stale ones)."""
        ...

    async def search_vector(
        self,
        query_vec: Sequence[float],
        tenant_id: str,
        kinds: Sequence[KnowledgeKind],
        k: int,
    ) -> list[VectorHit]:
        """Nearest neighbours by embedding, best first."""
        ...

    async def search_keyword(
        self,
        query: str,
        tenant_id: str,
        kinds: Sequence[KnowledgeKind],
        k: int,
    ) -> list[VectorHit]:
        """BM25 keyword matches, best first."""
        ...
