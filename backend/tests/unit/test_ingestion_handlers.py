from dataclasses import replace

import pytest

from kbbot.application.ingestion.chunker import StructureAwareChunker
from kbbot.application.ingestion.delete_document import DeleteDocument
from kbbot.application.ingestion.handlers import (
    INGEST_UPLOAD,
    INGEST_URL,
    RESYNC_URLS,
    IngestionHandlers,
    filename_from_url,
)
from kbbot.application.ingestion.ingest_document import IngestDocument
from kbbot.application.ingestion.uploads import upload_key
from kbbot.core.errors import FetchFailed, NotFound, ValidationFailed
from kbbot.domain.models import (
    FetchedResource,
    IngestionJob,
    JobCounts,
    JobStatus,
    Source,
    SourceStatus,
    SourceType,
)
from kbbot.infrastructure.parsing.html_parser import HtmlParser
from kbbot.infrastructure.parsing.markdown_parser import MarkdownParser
from kbbot.infrastructure.parsing.registry import ParserRegistry
from tests.fakes import (
    FakeEmbedder,
    FakeWebFetcher,
    InMemoryDocumentRepository,
    InMemoryFileStore,
    InMemoryVectorStore,
)

FAQ = "# Returns\n\nReturn within 7 days.\n\n## Refunds\n\nRefunds take 3 days."
PAGE = "<html><head><title>Shipping</title></head><body><main><h1>Shipping</h1>"
PAGE += "<p>We ship in 2 days.</p></main></body></html>"
URL = "https://shop.example/help/shipping"
RESYNC = IngestionJob(tenant_id="t1", kind=RESYNC_URLS, status=JobStatus.RUNNING)


class World:
    def __init__(self) -> None:
        self.documents = InMemoryDocumentRepository()
        self.vectors = InMemoryVectorStore()
        self.files = InMemoryFileStore()
        self.fetcher = FakeWebFetcher()
        self.handlers = IngestionHandlers(
            ingest=lambda: IngestDocument(
                parser=ParserRegistry([MarkdownParser(), HtmlParser()]),
                chunker=StructureAwareChunker(chunk_size=200, chunk_overlap=20),
                embedder=FakeEmbedder(),
                vectors=self.vectors,
                documents=self.documents,
            ),
            delete=lambda: DeleteDocument(documents=self.documents, vectors=self.vectors),
            documents=self.documents,
            files=self.files,
            fetcher=self.fetcher,
        )

    async def upload_source(self, data: str = FAQ, filename: str = "returns.md") -> Source:
        source = Source(tenant_id="t1", type=SourceType.UPLOAD, name=filename)
        await self.documents.save_source(source)
        await self.files.save(upload_key("t1", source.id, filename), data.encode())
        return source

    async def url_source(self, url: str = URL) -> Source:
        source = Source(tenant_id="t1", type=SourceType.URL, name=url, uri=url)
        await self.documents.save_source(source)
        return source

    async def status(self, source: Source) -> SourceStatus:
        stored = await self.documents.get_source("t1", source.id)
        assert stored is not None
        return stored.status


def running(kind: str, source: Source) -> IngestionJob:
    return IngestionJob(tenant_id="t1", kind=kind, source_id=source.id, status=JobStatus.RUNNING)


def upload_payload(source: Source, filename: str = "returns.md", **extra: object) -> dict:
    return {"file_key": upload_key("t1", source.id, filename), "filename": filename, **extra}


async def test_upload_is_ingested_counted_and_source_ready() -> None:
    w = World()
    source = await w.upload_source()
    job = await w.handlers.ingest_upload(running(INGEST_UPLOAD, source), upload_payload(source))

    assert job.counts.documents_seen == 1
    assert job.counts.documents_ingested == 1
    assert job.counts.chunks_written == len(w.vectors.records) > 0
    assert await w.status(source) is SourceStatus.READY
    document = await w.documents.get_document_by_uri("t1", "upload://returns.md")
    assert document is not None
    assert document.source_id == source.id


async def test_same_upload_again_is_skipped_and_new_source_takes_over_document() -> None:
    w = World()
    first = await w.upload_source()
    await w.handlers.ingest_upload(running(INGEST_UPLOAD, first), upload_payload(first))
    second = await w.upload_source()
    job = await w.handlers.ingest_upload(running(INGEST_UPLOAD, second), upload_payload(second))
    assert job.counts.documents_skipped == 1
    assert job.counts.chunks_written == 0
    assert len(w.documents.documents) == 1

    changed = await w.upload_source(FAQ.replace("7 days", "14 days"))
    job = await w.handlers.ingest_upload(running(INGEST_UPLOAD, changed), upload_payload(changed))
    assert job.counts.documents_ingested == 1
    (document,) = w.documents.documents.values()
    assert document.source_id == changed.id  # same file name → same document, updated


async def test_upload_failure_marks_source_failed() -> None:
    w = World()
    source = await w.upload_source(filename="notes.xyz")
    with pytest.raises(ValidationFailed):
        await w.handlers.ingest_upload(
            running(INGEST_UPLOAD, source), upload_payload(source, "notes.xyz")
        )
    assert await w.status(source) is SourceStatus.FAILED


async def test_missing_stored_file_fails_clearly() -> None:
    w = World()
    source = await w.upload_source()
    w.files.files.clear()
    with pytest.raises(NotFound, match="upload it again"):
        await w.handlers.ingest_upload(running(INGEST_UPLOAD, source), upload_payload(source))


async def test_payload_and_source_are_validated() -> None:
    w = World()
    source = await w.upload_source()
    with pytest.raises(ValidationFailed, match="file_key"):
        await w.handlers.ingest_upload(running(INGEST_UPLOAD, source), {"filename": "a.md"})
    with pytest.raises(ValidationFailed, match="not url"):
        await w.handlers.ingest_url(running(INGEST_URL, source), {})
    with pytest.raises(NotFound):
        await w.handlers.ingest_upload(
            replace(running(INGEST_UPLOAD, source), tenant_id="t2"), upload_payload(source)
        )
    with pytest.raises(ValidationFailed, match="needs a source"):
        await w.handlers.ingest_upload(
            replace(running(INGEST_UPLOAD, source), source_id=None), upload_payload(source)
        )


async def test_url_is_fetched_parsed_by_content_type_and_ingested() -> None:
    w = World()
    w.fetcher.page(URL, PAGE)  # no extension in the URL: the content type picks the parser
    source = await w.url_source()
    job = await w.handlers.ingest_url(running(INGEST_URL, source), {})
    assert job.counts.documents_ingested == 1
    assert w.fetcher.fetched == [URL]
    document = await w.documents.get_document_by_uri("t1", URL)
    assert document is not None
    assert document.title == "Shipping"
    assert await w.status(source) is SourceStatus.READY


async def test_redirected_url_keeps_the_source_url_as_document_uri() -> None:
    w = World()
    final = "https://shop.example/help/shipping-2025.html"
    w.fetcher.pages[URL] = FetchedResource(
        url=URL, final_url=final, content=PAGE.encode(), content_type="text/html"
    )
    source = await w.url_source()
    await w.handlers.ingest_url(running(INGEST_URL, source), {})
    document = await w.documents.get_document_by_uri("t1", URL)
    assert document is not None
    assert document.metadata["final_url"] == final


async def test_page_gone_deletes_its_document_and_fails() -> None:
    w = World()
    w.fetcher.page(URL, PAGE)
    source = await w.url_source()
    await w.handlers.ingest_url(running(INGEST_URL, source), {})
    assert w.vectors.records

    del w.fetcher.pages[URL]  # now answers 404
    with pytest.raises(NotFound):
        await w.handlers.ingest_url(running(INGEST_URL, source), {})
    assert await w.documents.get_document_by_uri("t1", URL) is None
    assert not w.vectors.records
    assert await w.status(source) is SourceStatus.FAILED


async def test_network_failure_keeps_the_existing_document() -> None:
    w = World()
    w.fetcher.page(URL, PAGE)
    source = await w.url_source()
    await w.handlers.ingest_url(running(INGEST_URL, source), {})

    w.fetcher.pages[URL] = FetchFailed("shop.example answered HTTP 503")
    with pytest.raises(FetchFailed):
        await w.handlers.ingest_url(running(INGEST_URL, source), {})
    assert await w.documents.get_document_by_uri("t1", URL) is not None
    assert w.vectors.records


async def test_release_sources_fails_sources_left_syncing() -> None:
    w = World()
    stuck = await w.upload_source()
    await w.documents.save_source(replace(stuck, status=SourceStatus.SYNCING))
    ready = await w.url_source()
    await w.documents.save_source(replace(ready, status=SourceStatus.READY))

    await w.handlers.release_sources([running(INGEST_UPLOAD, stuck), running(INGEST_URL, ready)])
    assert await w.status(stuck) is SourceStatus.FAILED
    assert await w.status(ready) is SourceStatus.READY


async def test_a_resync_job_releases_the_page_it_was_at() -> None:
    w = World()
    stuck = await w.url_source()
    await w.documents.set_source_status("t1", stuck.id, SourceStatus.SYNCING)
    await w.handlers.release_sources([IngestionJob(tenant_id="t1", kind=RESYNC_URLS)])
    assert await w.status(stuck) is SourceStatus.FAILED


async def test_resync_checks_every_page_and_a_failing_one_does_not_stop_it() -> None:
    w = World()
    pages = {n: f"https://shop.example/{n}" for n in ("same", "changed", "gone", "down", "broken")}
    sources = {n: await w.url_source(url) for n, url in pages.items()}
    await w.upload_source()  # not a web page
    for url in pages.values():
        w.fetcher.page(url, PAGE)
    job = await w.handlers.resync_urls(RESYNC, {})
    assert job.counts == JobCounts(documents_seen=5, documents_ingested=5, chunks_written=5)

    w.fetcher.page(pages["changed"], PAGE.replace("2 days", "3 days"))
    del w.fetcher.pages[pages["gone"]]
    w.fetcher.pages[pages["down"]] = FetchFailed("HTTP 503")
    w.fetcher.pages[pages["broken"]] = RuntimeError("bug")
    counts = (await w.handlers.resync_urls(RESYNC, {})).counts
    assert (counts.documents_seen, counts.documents_failed) == (5, 3)
    assert (counts.documents_ingested, counts.documents_skipped) == (1, 1)

    uris = {d.uri for d in w.documents.documents.values()}
    assert uris == {pages[n] for n in ("same", "changed", "down", "broken")}  # only "gone" went
    assert await w.status(sources["same"]) is SourceStatus.READY
    assert await w.status(sources["down"]) is SourceStatus.FAILED

    w.fetcher.page(pages["gone"], PAGE)  # the page is back
    await w.handlers.resync_urls(RESYNC, {})
    assert await w.documents.get_document_by_uri("t1", pages["gone"]) is not None


async def test_resync_fails_only_if_no_page_could_be_updated() -> None:
    w = World()
    assert (await w.handlers.resync_urls(RESYNC, {})).counts == JobCounts()  # nothing to do
    await w.url_source()
    w.fetcher.pages[URL] = FetchFailed("shop.example answered HTTP 503")
    with pytest.raises(FetchFailed, match=r"No page could be updated \(1\).*HTTP 503"):
        await w.handlers.resync_urls(RESYNC, {})


async def test_changes_made_while_a_page_is_fetched_are_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = World()
    renamed, deleted = await w.url_source(), await w.url_source("https://shop.example/old")
    for source in (renamed, deleted):
        w.fetcher.page(source.uri or "", PAGE)
    fetch = w.fetcher.fetch

    async def slow_fetch(url: str) -> FetchedResource:
        if url == URL:
            await w.documents.save_source(replace(renamed, name="New name"))
        else:
            await w.documents.delete_source("t1", deleted.id)
        return await fetch(url)

    monkeypatch.setattr(w.fetcher, "fetch", slow_fetch)
    counts = (await w.handlers.resync_urls(RESYNC, {})).counts
    assert (counts.documents_ingested, counts.documents_failed) == (1, 1)
    [source] = await w.documents.list_sources("t1")  # the deleted one did not come back
    assert (source.name, source.status) == ("New name", SourceStatus.READY)
    assert [d.uri for d in w.documents.documents.values()] == [URL]


async def test_a_page_deleted_since_the_job_started_is_left_out() -> None:
    w = World()
    first, second = await w.url_source("https://a.example/"), await w.url_source()
    w.fetcher.page("https://a.example/", PAGE)
    list_sources = w.documents.list_sources

    async def listed_then_deleted(tenant_id: str) -> list[Source]:
        found = await list_sources(tenant_id)
        await w.documents.delete_source("t1", second.id)
        return found

    w.documents.list_sources = listed_then_deleted  # type: ignore[method-assign]
    counts = (await w.handlers.resync_urls(RESYNC, {})).counts
    assert (counts.documents_seen, counts.documents_failed) == (1, 0)
    assert w.fetcher.fetched == [first.uri]


def test_as_mapping_names_every_kind() -> None:
    assert set(World().handlers.as_mapping()) == {INGEST_UPLOAD, INGEST_URL, RESYNC_URLS}


@pytest.mark.parametrize(
    ("filename", "key"),
    [
        ("Returns Policy.PDF", "t1/s1/original.pdf"),
        ("../../etc/passwd", "t1/s1/original"),
        ("C:\\Users\\me\\faq.docx", "t1/s1/original.docx"),
        ("ফেরত নীতি.md", "t1/s1/original.md"),
        ("weird.ex%e", "t1/s1/original"),
    ],
)
def test_upload_key_never_contains_the_user_file_name(filename: str, key: str) -> None:
    assert upload_key("t1", "s1", filename) == key


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("https://shop.example/help/shipping", "shipping"),
        ("https://shop.example/files/Return%20Policy.pdf", "Return Policy.pdf"),
        ("https://shop.example/", "shop.example"),
        ("https://shop.example/docs/?page=2", "docs"),
    ],
)
def test_filename_from_url(url: str, name: str) -> None:
    assert filename_from_url(url) == name
