"""Use case: delete a document, its chunks and its vectors."""

from __future__ import annotations

import structlog

from kbbot.core.errors import NotFound
from kbbot.domain.ports import DocumentRepository, VectorStorePort

log = structlog.get_logger(__name__)


class DeleteDocument:
    """Remove a document so it can no longer be retrieved.

    Vectors go first: if deleting the rows then fails, the document is merely listed without
    being searchable, and a retry finishes the job. The other order could leave deleted
    content answerable from orphaned vectors.
    """

    def __init__(self, *, documents: DocumentRepository, vectors: VectorStorePort) -> None:
        self._documents = documents
        self._vectors = vectors

    async def execute(self, tenant_id: str, document_id: str) -> None:
        """Delete ``document_id`` of ``tenant_id``; :class:`NotFound` if it does not exist."""
        if await self._documents.get_document(tenant_id, document_id) is None:
            raise NotFound(f"Document {document_id} not found")
        removed = await self._vectors.delete_by_document(tenant_id, document_id)
        await self._documents.delete_document(tenant_id, document_id)
        log.info("document.deleted", document_id=document_id, vectors=removed)
