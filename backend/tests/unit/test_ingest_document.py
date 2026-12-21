import asyncio
from collections.abc import Collection, Sequence
from typing import Any

import pytest

from kbbot.application.ingestion.chunker import StructureAwareChunker
from kbbot.application.ingestion.delete_document import DeleteDocument
from kbbot.application.ingestion.ingest_document import (
    IngestDocument,
    IngestRequest,
    IngestResult,
    IngestStatus,
    content_hash,
    document_key,
)
from kbbot.application.ingestion.uploads import upload_key
from kbbot.core.concurrency import KeyedLock
from kbbot.core.errors import NotFound, ValidationFailed
from kbbot.domain.models import Chunk, Document, KnowledgeKind, Source, SourceType
from kbbot.infrastructure.parsing.markdown_parser import MarkdownParser
from kbbot.infrastructure.parsing.registry import ParserRegistry
from tests.fakes import (
    FakeEmbedder,
    InMemoryDocumentRepository,
    InMemoryFileStore,
    InMemoryVectorStore,
)

POLICY = "# Returns\n\nReturn within 7 days.\n\n## Refunds\n\nRefunds take 3 days."


class FailingSaveRepository(InMemoryDocumentRepository):
    async def save_document_with_chunks(self, document: Document, chunks: Sequence[Chunk]) -> None:
        raise RuntimeError("app.db is locked")


class FailingCleanupStore(InMemoryVectorStore):
    fail_cleanup = False

    async def delete_by_document(
        self, tenant_id: str, document_id: str, *, keep_ids: Sequence[str] = ()
    ) -> int:
        if self.fail_cleanup:
            raise RuntimeError("vectors.db is locked")
        return await super().delete_by_document(tenant_id, document_id, keep_ids=keep_ids)


class Harness:
    def __init__(
        self,
        *,
        documents: InMemoryDocumentRepository | None = None,
        vectors: InMemoryVectorStore | None = None,
        batch: int = 16,
        locks: KeyedLock | None = None,
        embedder: FakeEmbedder | None = None,
    ) -> None:
        self.documents = documents or InMemoryDocumentRepository()
        self.vectors = vectors or InMemoryVectorStore()
        self.embedder = embedder or FakeEmbedder()
        self.use_case = IngestDocument(
            parser=ParserRegistry([MarkdownParser()]),
            chunker=StructureAwareChunker(chunk_size=200, chunk_overlap=20),
            embedder=self.embedder,
            vectors=self.vectors,
            documents=self.documents,
            embed_batch_size=batch,
            locks=locks,
        )

    async def ingest(
        self,
        markdown: str = POLICY,
        *,
        tenant: str = "t1",
        uri: str = "upload://returns.md",
        **kw: Any,
    ) -> IngestResult:
        return await self.use_case.execute(
            IngestRequest(
                tenant_id=tenant,
                source_id="s1",
                uri=uri,
                filename="returns.md",
                data=markdown.encode(),
                **kw,
            )
        )

    def vector_ids(self, tenant: str = "t1") -> set[str]:
        return {r.id for r in self.vectors.records.values() if r.tenant_id == tenant}

    def chunk_ids(self) -> set[str]:
        return set(self.documents.chunks)


async def test_new_document_is_chunked_embedded_and_indexed() -> None:
    h = Harness(batch=1)
    result = await h.ingest(metadata={"uploaded_by": "admin"})

    assert result.status is IngestStatus.INGESTED
    assert result.chunks == 2
    document = result.document
    assert document.title == "Returns"
    assert document.content_hash == content_hash("Returns", POLICY)
    assert document.metadata["parser"] == "markdown"
    assert document.metadata["uploaded_by"] == "admin"
    assert await h.documents.get_document("t1", document.id) == document
    assert h.vector_ids() == h.chunk_ids()  # one vector per stored chunk, same ids
    assert h.embedder.calls == 2  # batch size 1, two chunks

    record = h.vectors.records[min(h.chunk_ids())]
    assert record.kind is KnowledgeKind.CHUNK
    assert record.document_id == document.id
    assert record.metadata["title"] == "Returns"
    assert record.metadata["uri"] == "upload://returns.md"
    assert record.metadata["source_id"] == "s1"
    assert record.text.startswith("Returns")


async def test_unchanged_content_is_skipped() -> None:
    h = Harness()
    first = await h.ingest()
    calls, vectors = h.embedder.calls, h.vector_ids()

    second = await h.ingest()

    assert second.status is IngestStatus.SKIPPED
    assert second.document == first.document
    assert second.chunks == 2
    assert h.embedder.calls == calls  # nothing re-embedded
    assert h.vector_ids() == vectors


async def test_force_reingests_unchanged_content() -> None:
    h = Harness()
    first = await h.ingest()
    old_ids = h.vector_ids()
    second = await h.ingest(force=True)

    assert second.status is IngestStatus.INGESTED
    assert second.document.id == first.document.id
    assert h.vector_ids() == h.chunk_ids() == old_ids  # the same text keeps its id
    assert h.embedder.calls == 2  # but is embedded again


async def test_changed_content_replaces_chunks_and_vectors() -> None:
    h = Harness()
    first = await h.ingest()
    old_ids = h.vector_ids()

    second = await h.ingest(POLICY.replace("7 days", "14 days"))

    assert second.status is IngestStatus.INGESTED
    assert second.document.id == first.document.id
    assert second.document.content_hash != first.document.content_hash
    assert second.document.updated_at >= first.document.updated_at
    assert h.vector_ids() == h.chunk_ids()
    (kept,) = h.vector_ids() & old_ids  # only the section that did not change
    assert "Refunds take 3 days." in h.documents.chunks[kept].text
    assert not any("7 days" in r.text for r in h.vectors.records.values())
    assert any("14 days" in r.text for r in h.vectors.records.values())


async def test_sections_with_the_same_text_have_their_own_ids() -> None:
    twice = "# Returns\n\n## Note\n\nAsk us.\n\n## Note\n\nAsk us."
    h = Harness()
    assert (await h.ingest(twice)).chunks == 2
    before = h.chunk_ids()
    await h.ingest(twice + "\n\n## Note\n\nAsk us.")
    assert len(h.chunk_ids()) == 3
    assert before < h.chunk_ids()


async def test_removed_chunks_are_announced_before_anything_changes() -> None:
    h = Harness()
    seen: list[tuple[str, set[str]]] = []

    async def removed(tenant_id: str, ids: Collection[str]) -> None:
        assert set(ids) <= h.vector_ids(tenant_id)
        assert set(ids) <= h.chunk_ids()
        seen.append((tenant_id, set(ids)))

    h.use_case._on_chunks_removed = removed
    await h.ingest()
    await h.ingest()
    await h.ingest(force=True)
    assert seen == []  # new, unchanged, and embedded again

    old = next(c for c in h.documents.chunks.values() if "7 days" in c.text)
    changed = await h.ingest(POLICY.replace("7 days", "14 days"))
    assert seen == [("t1", {old.id})]

    current = h.chunk_ids()
    delete = DeleteDocument(documents=h.documents, vectors=h.vectors, on_chunks_removed=removed)
    await delete.execute("t1", changed.document.id)
    assert seen[1:] == [("t1", current)]


async def test_a_failed_announcement_keeps_the_old_document() -> None:
    h = Harness()
    first = await h.ingest()
    before = h.vector_ids()

    async def broken(tenant_id: str, ids: Collection[str]) -> None:
        raise RuntimeError("app.db is locked")

    h.use_case._on_chunks_removed = broken
    with pytest.raises(RuntimeError):
        await h.ingest(POLICY.replace("7 days", "14 days"))
    assert h.vector_ids() == h.chunk_ids() == before
    assert (await h.documents.get_document("t1", first.document.id)) == first.document


async def test_title_override_changes_hash_and_prefix() -> None:
    h = Harness()
    await h.ingest()
    result = await h.ingest(title="Return policy (2026)")

    assert result.status is IngestStatus.INGESTED
    assert result.document.title == "Return policy (2026)"
    assert all(r.text.startswith("Return policy (2026)") for r in h.vectors.records.values())


async def test_failed_db_write_discards_new_vectors_and_keeps_old_state() -> None:
    h = Harness()
    first = await h.ingest()
    old_vectors, old_chunks = h.vector_ids(), h.chunk_ids()

    failing = Harness(documents=FailingSaveRepository(), vectors=h.vectors)
    failing.documents.documents = dict(h.documents.documents)
    failing.documents.chunks = dict(h.documents.chunks)
    with pytest.raises(RuntimeError, match="locked"):
        await failing.ingest(POLICY.replace("7 days", "30 days"))

    assert h.vector_ids() == old_vectors  # new vectors rolled back, old ones untouched
    assert failing.chunk_ids() == old_chunks
    stored = await failing.documents.get_document("t1", first.document.id)
    assert stored is not None
    assert stored.content_hash == first.document.content_hash  # next run will retry


class BrokenDeleteStore(InMemoryVectorStore):
    async def delete_ids(self, tenant_id: str, ids: Sequence[str]) -> int:
        raise OSError("vectors.db is gone")


async def test_failed_rollback_still_raises_the_original_db_error() -> None:
    h = Harness(documents=FailingSaveRepository(), vectors=BrokenDeleteStore())
    with pytest.raises(RuntimeError, match=r"app\.db is locked"):
        await h.ingest()
    assert await h.documents.get_document_by_uri("t1", "upload://returns.md") is None


async def test_failed_cleanup_keeps_ingest_and_next_ingest_heals() -> None:
    store = FailingCleanupStore()
    h = Harness(vectors=store)
    await h.ingest()
    stale = h.vector_ids()

    store.fail_cleanup = True
    result = await h.ingest(POLICY.replace("7 days", "10 days"))
    assert result.status is IngestStatus.INGESTED  # cleanup failure does not fail the ingest
    assert stale <= h.vector_ids()  # leftovers still there

    store.fail_cleanup = False
    await h.ingest(POLICY.replace("7 days", "12 days"))
    assert h.vector_ids() == h.chunk_ids()  # all leftovers removed, only current chunks


class YieldingEmbedder(FakeEmbedder):
    """Gives other tasks a turn while "embedding", like the real model running in a thread."""

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        await asyncio.sleep(0.01)
        return await super().embed_documents(texts)


async def test_concurrent_ingests_of_one_new_uri_create_one_document() -> None:
    h = Harness(embedder=YieldingEmbedder())
    await asyncio.gather(h.ingest(), h.ingest(POLICY.replace("7 days", "9 days")))
    assert len(h.documents.documents) == 1
    assert h.vector_ids() == h.chunk_ids()  # no vectors of a lost duplicate


async def test_use_cases_sharing_locks_serialise_ingest_and_delete() -> None:
    locks = KeyedLock()
    h = Harness(locks=locks)
    first = await h.ingest()
    delete = DeleteDocument(documents=h.documents, vectors=h.vectors, locks=locks)
    async with locks(document_key("t1", first.document.uri)):  # an ingest is running
        pending = asyncio.create_task(delete.execute("t1", first.document.id))
        await asyncio.sleep(0.01)
        assert not pending.done()
        assert h.vector_ids()  # nothing deleted while the document is locked
    await pending
    assert not h.vector_ids()


async def test_same_uri_in_two_tenants_are_separate_documents() -> None:
    h = Harness()
    a = await h.ingest(tenant="t1")
    b = await h.ingest(tenant="t2")

    assert b.status is IngestStatus.INGESTED
    assert a.document.id != b.document.id
    assert h.vector_ids("t1").isdisjoint(h.vector_ids("t2"))


async def test_document_without_body_text_is_rejected() -> None:
    with pytest.raises(ValidationFailed, match="No text to index"):
        await Harness().ingest("# Only a heading")


def test_batch_size_must_be_positive() -> None:
    with pytest.raises(ValidationFailed):
        IngestDocument(
            parser=ParserRegistry([]),
            chunker=StructureAwareChunker(chunk_size=10, chunk_overlap=0),
            embedder=FakeEmbedder(),
            vectors=InMemoryVectorStore(),
            documents=InMemoryDocumentRepository(),
            embed_batch_size=0,
        )


# --------------------------------------------------------------------------- delete


async def test_delete_removes_document_chunks_and_vectors() -> None:
    h = Harness()
    kept = await h.ingest(uri="upload://other.md")
    doomed = await h.ingest()

    await DeleteDocument(documents=h.documents, vectors=h.vectors).execute("t1", doomed.document.id)

    assert await h.documents.get_document("t1", doomed.document.id) is None
    assert all(r.document_id == kept.document.id for r in h.vectors.records.values())
    assert all(c.document_id == kept.document.id for c in h.documents.chunks.values())


async def test_delete_removes_the_stored_upload_but_not_other_files() -> None:
    h = Harness()
    upload = await h.ingest(uri="upload://returns.md")
    page = await h.ingest(uri="https://shop.example/returns")
    files = InMemoryFileStore()
    own_key = upload_key("t1", upload.document.source_id, "returns.md")
    files.files = {own_key: b"original", "t1/other/original.pdf": b"keep"}
    delete = DeleteDocument(documents=h.documents, vectors=h.vectors, files=files)

    await delete.execute("t1", upload.document.id)
    assert own_key not in files.files
    await delete.execute("t1", page.document.id)  # not an upload: no file to touch
    assert files.files == {"t1/other/original.pdf": b"keep"}


@pytest.mark.parametrize(
    ("kind", "keep_source", "remains"),
    [
        (SourceType.URL, False, False),
        (SourceType.URL, True, True),  # gone from the web: it may come back
        (SourceType.UPLOAD, False, True),
        (SourceType.HF_DATASET, False, True),  # has other documents
    ],
)
async def test_deleting_a_web_page_deletes_its_source(
    kind: SourceType, keep_source: bool, remains: bool
) -> None:
    h = Harness()
    source = Source(tenant_id="t1", type=kind, name="s", uri="https://shop.example/a", id="s1")
    await h.documents.save_source(source)
    result = await h.ingest(uri="https://shop.example/a")
    delete = DeleteDocument(documents=h.documents, vectors=h.vectors)
    await delete.execute("t1", result.document.id, keep_source=keep_source)
    assert (await h.documents.get_source("t1", "s1") is not None) is remains
    assert (h.documents.documents, h.chunk_ids(), h.vector_ids()) == ({}, set(), set())


async def test_delete_succeeds_when_the_stored_file_cannot_be_removed() -> None:
    class BrokenFiles(InMemoryFileStore):
        async def delete(self, key: str) -> None:
            raise OSError("file in use")

    h = Harness()
    upload = await h.ingest(uri="upload://returns.md")
    delete = DeleteDocument(documents=h.documents, vectors=h.vectors, files=BrokenFiles())
    await delete.execute("t1", upload.document.id)
    assert await h.documents.get_document("t1", upload.document.id) is None


async def test_delete_unknown_or_foreign_document_is_not_found() -> None:
    h = Harness()
    result = await h.ingest(tenant="t1")
    delete = DeleteDocument(documents=h.documents, vectors=h.vectors)

    with pytest.raises(NotFound):
        await delete.execute("t1", "missing")
    with pytest.raises(NotFound):
        await delete.execute("t2", result.document.id)  # another tenant's document
    assert h.vector_ids("t1")  # nothing was deleted
