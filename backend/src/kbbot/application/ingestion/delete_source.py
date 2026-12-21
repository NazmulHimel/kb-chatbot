"""Use case: delete a source with everything that came from it."""

from __future__ import annotations

from contextlib import suppress

import structlog

from kbbot.application.ingestion.delete_document import DeleteDocument
from kbbot.application.ingestion.ingest_document import document_key
from kbbot.application.ingestion.uploads import upload_key, upload_uri
from kbbot.core.concurrency import KeyedLock
from kbbot.core.errors import NotFound
from kbbot.domain.models import Source, SourceType
from kbbot.domain.ports import DocumentRepository, FileStorePort

log = structlog.get_logger(__name__)


class DeleteSource:
    """Works for sources without a document too: a mistyped address, a page that is gone or a
    file that could not be read. Otherwise the re-sync would try such a page forever."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        files: FileStorePort,
        delete_document: DeleteDocument,
        locks: KeyedLock,
    ) -> None:
        self._documents = documents
        self._files = files
        self._delete_document = delete_document
        self._locks = locks  # the ones ingests and document deletes use

    async def execute(self, tenant_id: str, source_id: str) -> None:
        """:class:`NotFound` if the tenant has no such source."""
        source = await self._documents.get_source(tenant_id, source_id)
        if source is None:
            raise NotFound(f"Source {source_id} not found")
        while not await self._delete_if_empty(source):
            for document in await self._documents.list_documents(tenant_id, source_id=source_id):
                with suppress(NotFound):  # deleted by somebody else meanwhile
                    await self._delete_document.execute(tenant_id, document.id)
        log.info("source.deleted", source_id=source_id, type=str(source.type))

    async def _delete_if_empty(self, source: Source) -> bool:
        """Under the document's lock, so an ingest that is running cannot add one now."""
        upload = source.type is SourceType.UPLOAD
        uri = upload_uri(source.name) if upload else source.uri or ""
        async with self._locks(document_key(source.tenant_id, uri)):
            if await self._documents.list_documents(source.tenant_id, source_id=source.id):
                return False
            await self._documents.delete_source(source.tenant_id, source.id)
            if upload:
                await self._delete_file(source)
            return True

    async def _delete_file(self, source: Source) -> None:
        key = upload_key(source.tenant_id, source.id, source.name)
        try:
            await self._files.delete(key)
        except Exception as exc:  # the source is gone either way
            log.warning("source.upload_not_deleted", key=key, error=type(exc).__name__)
