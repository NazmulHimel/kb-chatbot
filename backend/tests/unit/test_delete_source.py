import pytest

from kbbot.application.ingestion.delete_document import DeleteDocument
from kbbot.application.ingestion.delete_source import DeleteSource
from kbbot.core.concurrency import KeyedLock
from kbbot.core.errors import NotFound
from kbbot.domain.models import Document, Source, SourceType
from tests.fakes import InMemoryDocumentRepository, InMemoryFileStore, InMemoryVectorStore

URI = "https://shop.example/help"


class World:
    def __init__(self) -> None:
        self.documents = InMemoryDocumentRepository()
        self.files = InMemoryFileStore()
        self.locks = KeyedLock()
        self.delete = DeleteSource(
            documents=self.documents,
            files=self.files,
            delete_document=DeleteDocument(
                documents=self.documents, vectors=InMemoryVectorStore(), locks=self.locks
            ),
            locks=self.locks,
        )

    async def source(self, kind: SourceType = SourceType.URL, uri: str | None = URI) -> Source:
        source = Source(tenant_id="t1", type=kind, name="faq.md", uri=uri)
        await self.documents.save_source(source)
        return source

    async def document(self, source: Source, uri: str = URI) -> None:
        document = Document(
            tenant_id="t1", source_id=source.id, title="Help", uri=uri, content_hash="x"
        )
        await self.documents.save_document(document)


async def test_deletes_every_document_of_the_source_only() -> None:
    w = World()
    source, other = await w.source(SourceType.HF_DATASET), await w.source()
    for n in range(3):
        await w.document(source, f"hf://bitext/{n}")
    await w.document(other)
    await w.delete.execute("t1", source.id)
    assert [s.id for s in await w.documents.list_sources("t1")] == [other.id]
    assert [d.uri for d in w.documents.documents.values()] == [URI]


async def test_an_unreadable_upload_leaves_no_file() -> None:
    w = World()
    source = await w.source(SourceType.UPLOAD, None)
    w.files.files = {f"t1/{source.id}/original.md": b"", "t1/other/original.md": b"keep"}
    await w.delete.execute("t1", source.id)
    assert w.files.files == {"t1/other/original.md": b"keep"}
    with pytest.raises(NotFound):
        await w.delete.execute("t1", source.id)


async def test_a_document_that_an_ingest_adds_meanwhile_is_deleted_too() -> None:
    w = World()
    source = await w.source()
    list_documents = w.documents.list_documents
    locked: list[bool] = []

    async def ingested_first(tenant_id: str, *, source_id: str | None = None) -> list[Document]:
        locked.append(w.locks.busy_keys == 1)
        if len(locked) == 1:  # the ingest held the lock and has just finished
            await w.document(source)
        return await list_documents(tenant_id, source_id=source_id)

    w.documents.list_documents = ingested_first  # type: ignore[method-assign]
    await w.delete.execute("t1", source.id)
    assert (w.documents.documents, w.documents.sources) == ({}, {})
    assert locked[:3] == [True, False, True]  # checked, deleted, checked again
