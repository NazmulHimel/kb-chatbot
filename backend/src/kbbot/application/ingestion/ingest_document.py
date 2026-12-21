"""Use case: parse, chunk, embed and index one document, skipping unchanged content.

``app.db`` (documents, chunks) and the vector store are separate SQLite files, so one
transaction cannot cover both. Writes are ordered so every failure leaves a state that the
next run repairs (docs/adr/0005-ingestion-consistency.md):

0. tell ``on_chunks_removed`` which old chunks are about to go, so answers learned from them
   are taken out of use first;
1. upsert vectors for the new chunks (the old vectors still serve searches);
2. save the document (with its new content hash) and its chunks in one app.db transaction;
   if this fails, the new vectors are deleted again and the old state is untouched;
3. delete the document's other vectors (the old chunks, and leftovers of any earlier failed
   cleanup). If this fails the ingest still succeeds; the next ingest removes them.

A chunk whose text is the same as before keeps its id, so citations and learned answers still
point to it after an edit elsewhere in the document.

Ingests of the same ``(tenant, uri)`` run one at a time (a shared :class:`KeyedLock`), so two
jobs for one new file cannot both create a document. The unique index on
``documents(tenant_id, uri)`` backs this up across processes.
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

import structlog

from kbbot.core.concurrency import KeyedLock
from kbbot.core.errors import ValidationFailed
from kbbot.core.logging import log_step
from kbbot.domain.ids import new_id
from kbbot.domain.models import (
    Chunk,
    Document,
    KnowledgeKind,
    ParsedDocument,
    TextChunk,
    VectorRecord,
    freeze,
    utcnow,
)
from kbbot.domain.ports import (
    ChunkerPort,
    DocumentRepository,
    EmbedderPort,
    ParserPort,
    VectorStorePort,
)

log = structlog.get_logger(__name__)

# Called with the tenant and the ids of chunks before they are removed.
ChunksRemoved = Callable[[str, Collection[str]], Awaitable[object]]


class IngestStatus(StrEnum):
    """What an ingest did."""

    INGESTED = "ingested"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True, kw_only=True)
class IngestRequest:
    """One file or page to ingest. ``uri`` identifies the document within the tenant."""

    tenant_id: str
    source_id: str
    uri: str
    filename: str
    data: bytes
    content_type: str | None = None
    title: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    force: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class IngestResult:
    """The stored document and how many chunks it has."""

    status: IngestStatus
    document: Document
    chunks: int


def content_hash(title: str, markdown: str) -> str:
    """sha256 of what the chunks are built from: the title (it is in every chunk) and text."""
    return hashlib.sha256(f"{title}\n\n{markdown}".encode()).hexdigest()


def document_key(tenant_id: str, uri: str) -> tuple[str, str, str]:
    """Lock key for work on one document (ingest and delete share it)."""
    return ("document", tenant_id, uri)


class IngestDocument:
    """Parse → hash → (skip if unchanged) → chunk → embed → index, for one document."""

    def __init__(
        self,
        *,
        parser: ParserPort,
        chunker: ChunkerPort,
        embedder: EmbedderPort,
        vectors: VectorStorePort,
        documents: DocumentRepository,
        embed_batch_size: int = 16,
        locks: KeyedLock | None = None,
        on_chunks_removed: ChunksRemoved | None = None,
    ) -> None:
        if embed_batch_size <= 0:
            raise ValidationFailed("embed_batch_size must be > 0")
        self._parser = parser
        self._chunker = chunker
        self._embedder = embedder
        self._vectors = vectors
        self._documents = documents
        self._batch = embed_batch_size
        self._locks = KeyedLock() if locks is None else locks
        self._on_chunks_removed = on_chunks_removed

    async def execute(self, request: IngestRequest) -> IngestResult:
        """Ingest ``request``; unchanged content (same hash) is skipped unless ``force``."""
        async with self._locks(document_key(request.tenant_id, request.uri)):
            return await self._execute(request)

    async def _execute(self, request: IngestRequest) -> IngestResult:
        parsed = await self._parser.parse(request.data, request.filename, request.content_type)
        title = (request.title or "").strip() or parsed.title
        digest = content_hash(title, parsed.markdown)

        existing = await self._documents.get_document_by_uri(request.tenant_id, request.uri)
        old = await self._documents.list_chunks(request.tenant_id, existing.id) if existing else []
        if existing is not None and existing.content_hash == digest and not request.force:
            log.info("ingest.skipped", document_id=existing.id, reason="unchanged")
            return IngestResult(status=IngestStatus.SKIPPED, document=existing, chunks=len(old))

        with log_step("ingest.chunk"):
            text_chunks = self._chunker.chunk(replace(parsed, title=title))
        if not text_chunks:
            raise ValidationFailed(f"No text to index in {request.filename}")

        document = self._document(request, parsed, title, digest, existing)
        ids = _keep_ids(old, text_chunks)
        chunks = [self._chunk(document, c, i) for c, i in zip(text_chunks, ids, strict=True)]
        records = await self._embed(document, chunks)
        old_ids = {c.id for c in old}
        removed = old_ids - set(ids)
        if removed and self._on_chunks_removed is not None:
            await self._on_chunks_removed(request.tenant_id, removed)
        await self._write(document, chunks, records, old_ids=old_ids)
        log.info("ingest.done", document_id=document.id, chunks=len(chunks))
        return IngestResult(status=IngestStatus.INGESTED, document=document, chunks=len(chunks))

    # ------------------------------------------------------------------ building

    @staticmethod
    def _document(
        request: IngestRequest,
        parsed: ParsedDocument,
        title: str,
        digest: str,
        existing: Document | None,
    ) -> Document:
        metadata = freeze({**parsed.metadata, **request.metadata})
        if existing is None:
            return Document(
                tenant_id=request.tenant_id,
                source_id=request.source_id,
                title=title,
                uri=request.uri,
                content_hash=digest,
                metadata=metadata,
            )
        return replace(
            existing,
            source_id=request.source_id,
            title=title,
            content_hash=digest,
            metadata=metadata,
            updated_at=utcnow(),
        )

    @staticmethod
    def _chunk(document: Document, text_chunk: TextChunk, chunk_id: str) -> Chunk:
        return Chunk(
            id=chunk_id,
            tenant_id=document.tenant_id,
            document_id=document.id,
            text=text_chunk.text,
            position=text_chunk.position,
            metadata=text_chunk.metadata,
        )

    async def _embed(self, document: Document, chunks: Sequence[Chunk]) -> list[VectorRecord]:
        vectors: list[list[float]] = []
        with log_step("ingest.embed", chunks=len(chunks)):
            for start in range(0, len(chunks), self._batch):
                batch = chunks[start : start + self._batch]
                vectors.extend(await self._embedder.embed_documents([c.text for c in batch]))
        if len(vectors) != len(chunks):
            raise ValidationFailed("Embedder returned a different number of vectors")
        return [
            VectorRecord(
                id=chunk.id,
                tenant_id=document.tenant_id,
                kind=KnowledgeKind.CHUNK,
                text=chunk.text,
                embedding=tuple(vector),
                document_id=document.id,
                metadata=freeze(
                    {
                        "title": document.title,
                        "uri": document.uri,
                        "source_id": document.source_id,
                        "position": chunk.position,
                        "heading_path": list(chunk.metadata.get("heading_path", ())),
                    }
                ),
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]

    # ------------------------------------------------------------------ writing

    async def _write(
        self,
        document: Document,
        chunks: Sequence[Chunk],
        records: Sequence[VectorRecord],
        *,
        old_ids: Collection[str],
    ) -> None:
        new_ids = [record.id for record in records]
        with log_step("ingest.index", chunks=len(records)):
            await self._vectors.upsert(records)
        try:
            await self._documents.save_document_with_chunks(document, chunks)
        except Exception:
            added = [i for i in new_ids if i not in old_ids]  # the others are still in use
            await self._discard_vectors(document.tenant_id, added)
            raise
        try:
            removed = await self._vectors.delete_by_document(
                document.tenant_id, document.id, keep_ids=new_ids
            )
        except Exception as exc:  # the ingest stands; the next ingest removes the leftovers
            log.warning(
                "ingest.old_vectors_kept", document_id=document.id, error=type(exc).__name__
            )
        else:
            if removed:
                log.info("ingest.old_vectors_removed", document_id=document.id, count=removed)

    async def _discard_vectors(self, tenant_id: str, ids: Sequence[str]) -> None:
        """Undo step 1 after step 2 failed; never hides the original error."""
        try:
            await self._vectors.delete_ids(tenant_id, ids)
        except Exception as exc:  # leftovers are removed by the next successful ingest
            log.warning("ingest.rollback_failed", count=len(ids), error=type(exc).__name__)


def _keep_ids(old: Sequence[Chunk], new: Sequence[TextChunk]) -> list[str]:
    """An id for each new chunk: that of an old chunk with the same text, or a new one."""
    known: dict[str, list[str]] = {}
    for chunk in reversed(old):
        known.setdefault(chunk.text, []).append(chunk.id)
    return [known[c.text].pop() if known.get(c.text) else new_id() for c in new]
