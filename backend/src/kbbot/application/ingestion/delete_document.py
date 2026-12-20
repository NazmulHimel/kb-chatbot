"""Use case: delete a document, its chunks and its vectors."""

from __future__ import annotations

import structlog

from kbbot.application.ingestion.ingest_document import document_key
from kbbot.application.ingestion.uploads import upload_filename, upload_key
from kbbot.core.concurrency import KeyedLock
from kbbot.core.errors import NotFound
from kbbot.domain.models import Document
from kbbot.domain.ports import DocumentRepository, FileStorePort, VectorStorePort

log = structlog.get_logger(__name__)


class DeleteDocument:
    """Remove a document so it can no longer be retrieved.

    Vectors go first: if deleting the rows then fails, the document is merely listed without
    being searchable, and a retry finishes the job. The other order could leave deleted
    content answerable from orphaned vectors. Shares the ingest lock of the document's uri,
    so a delete never interleaves with a re-ingest of the same document.

    For an uploaded document the stored original file is removed too, so deleting a document
    really removes its content from the server.
    """

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        vectors: VectorStorePort,
        files: FileStorePort | None = None,
        locks: KeyedLock | None = None,
    ) -> None:
        self._documents = documents
        self._vectors = vectors
        self._files = files
        self._locks = KeyedLock() if locks is None else locks

    async def execute(self, tenant_id: str, document_id: str) -> None:
        """Delete ``document_id`` of ``tenant_id``; :class:`NotFound` if it does not exist."""
        document = await self._documents.get_document(tenant_id, document_id)
        if document is None:
            raise NotFound(f"Document {document_id} not found")
        async with self._locks(document_key(tenant_id, document.uri)):
            removed = await self._vectors.delete_by_document(tenant_id, document_id)
            existed = await self._documents.delete_document(tenant_id, document_id)
            await self._delete_upload(document)
        log.info("document.deleted", document_id=document_id, vectors=removed, rows=existed)

    async def _delete_upload(self, document: Document) -> None:
        filename = upload_filename(document.uri)
        if self._files is None or filename is None:
            return
        key = upload_key(document.tenant_id, document.source_id, filename)
        try:
            await self._files.delete(key)
        except Exception as exc:  # the document is gone either way; the file can be removed later
            log.warning("document.upload_not_deleted", key=key, error=type(exc).__name__)
