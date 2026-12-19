"""Ingest → re-ingest → delete against the real SQLite repository and sqlite-vec store."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kbbot.application.ingestion.chunker import StructureAwareChunker
from kbbot.application.ingestion.delete_document import DeleteDocument
from kbbot.application.ingestion.ingest_document import (
    IngestDocument,
    IngestRequest,
    IngestStatus,
)
from kbbot.domain.models import KnowledgeKind, Source, SourceType
from kbbot.infrastructure.db.repositories import SqlDocumentRepository
from kbbot.infrastructure.parsing.docx_parser import DocxParser
from kbbot.infrastructure.parsing.markdown_parser import MarkdownParser
from kbbot.infrastructure.parsing.registry import ParserRegistry
from kbbot.infrastructure.vector.sqlite_vec_store import SqliteVecStore
from tests.documents import make_docx
from tests.fakes import FakeEmbedder

pytestmark = pytest.mark.integration

CHUNK = [KnowledgeKind.CHUNK]


async def test_ingest_reingest_and_delete(
    sessions: async_sessionmaker[AsyncSession], vector_store: SqliteVecStore
) -> None:
    documents = SqlDocumentRepository(sessions)
    source = Source(tenant_id="t1", type=SourceType.UPLOAD, name="uploads")
    await documents.save_source(source)
    ingest = IngestDocument(
        parser=ParserRegistry([MarkdownParser(), DocxParser()]),
        chunker=StructureAwareChunker(chunk_size=200, chunk_overlap=20),
        embedder=FakeEmbedder(dimension=4),  # the vector_store fixture is 4-dimensional
        vectors=vector_store,
        documents=documents,
        embed_batch_size=2,
    )

    def request(data: bytes, filename: str = "policy.docx") -> IngestRequest:
        return IngestRequest(
            tenant_id="t1",
            source_id=source.id,
            uri=f"upload://{filename}",
            filename=filename,
            data=data,
        )

    first = await ingest.execute(request(make_docx()))
    assert first.status is IngestStatus.INGESTED
    chunk_ids = {c.id for c in await documents.list_chunks("t1", first.document.id)}
    assert len(chunk_ids) == first.chunks
    hits = await vector_store.search_keyword("bKash refund", "t1", CHUNK, k=10)
    assert {h.id for h in hits} <= chunk_ids
    assert hits[0].metadata["title"] == "Return Policy"
    bangla = await vector_store.search_keyword("ফেরত", "t1", CHUNK, k=10)
    assert bangla  # Bangla text is searchable after ingestion

    again = await ingest.execute(request(make_docx()))
    assert again.status is IngestStatus.SKIPPED

    changed = await ingest.execute(request(make_docx(core_title="Returns 2026")))
    assert changed.status is IngestStatus.INGESTED
    assert changed.document.id == first.document.id
    new_ids = {c.id for c in await documents.list_chunks("t1", first.document.id)}
    assert new_ids.isdisjoint(chunk_ids)
    all_hits = await vector_store.search_keyword("Returns 2026 policy", "t1", CHUNK, k=50)
    assert {h.id for h in all_hits} == new_ids  # old vectors removed, no leftovers

    other = await ingest.execute(request(b"# Shipping\n\nDhaka 2 days.", "ship.md"))
    await DeleteDocument(documents=documents, vectors=vector_store).execute("t1", first.document.id)
    assert await documents.get_document("t1", first.document.id) is None
    assert await documents.list_chunks("t1", first.document.id) == []
    remaining = await vector_store.search_keyword("policy Dhaka bKash", "t1", CHUNK, k=50)
    assert {h.document_id for h in remaining} == {other.document.id}
