import asyncio

import pytest

from kbbot.application.ingestion.handlers import INGEST_UPLOAD, INGEST_URL
from kbbot.application.ingestion.submit import SubmitUpload, SubmitUrl, clean_filename
from kbbot.application.ingestion.uploads import upload_key
from kbbot.core.errors import PayloadTooLarge, ValidationFailed
from kbbot.domain.models import Source, SourceStatus
from tests.fakes import (
    FakeWebFetcher,
    InMemoryDocumentRepository,
    InMemoryFileStore,
    InMemoryJobQueue,
)


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("returns.md", "returns.md"),
        ("  returns.md ", "returns.md"),
        ("C:\\Users\\me\\Desktop\\returns.md", "returns.md"),
        ("/tmp/uploads/../returns.md", "returns.md"),
        ("ফেরত নীতি.pdf", "ফেরত নীতি.pdf"),
    ],
)
def test_clean_filename(raw: str, clean: str) -> None:
    assert clean_filename(raw) == clean


@pytest.mark.parametrize("raw", ["", "   ", "..", "dir/..", "bad\x00name.md", "a" * 253 + ".md"])
def test_clean_filename_rejects(raw: str) -> None:
    with pytest.raises(ValidationFailed):
        clean_filename(raw)


def test_clean_filename_length_limit_is_inclusive() -> None:
    assert len(clean_filename("a" * 252 + ".md")) == 255


UploadWorld = tuple[SubmitUpload, InMemoryDocumentRepository, InMemoryFileStore, InMemoryJobQueue]


def make_upload(max_bytes: int = 100) -> UploadWorld:
    documents, files, queue = InMemoryDocumentRepository(), InMemoryFileStore(), InMemoryJobQueue()
    use_case = SubmitUpload(
        documents=documents,
        files=files,
        queue=queue,
        allowed_extensions=[".md", ".pdf"],
        max_bytes=max_bytes,
    )
    return use_case, documents, files, queue


async def test_upload_stores_file_and_queues_job_with_payload() -> None:
    use_case, documents, files, _ = make_upload()
    submission = await use_case.execute(
        "t1", filename="Guide.MD", data=b"# Guide", content_type="text/markdown", title="T"
    )
    key = upload_key("t1", submission.source.id, "Guide.MD")
    assert files.files[key] == b"# Guide"
    assert submission.job.kind == INGEST_UPLOAD
    assert submission.job.source_id == submission.source.id
    assert await documents.get_source("t1", submission.source.id) == submission.source


async def test_upload_limits() -> None:
    use_case, documents, _, queue = make_upload(max_bytes=10)
    with pytest.raises(PayloadTooLarge):
        await use_case.execute("t1", filename="a.md", data=b"x" * 11)
    await use_case.execute("t1", filename="a.md", data=b"x" * 10)  # exactly the limit is fine
    with pytest.raises(ValidationFailed, match=r"\.exe are not accepted"):
        await use_case.execute("t1", filename="a.exe", data=b"x")
    assert len(queue.jobs) == 1
    assert len(documents.sources) == 1


async def test_reupload_reuses_the_source_per_tenant() -> None:
    use_case, documents, _, _ = make_upload()
    first = await use_case.execute("t1", filename="a.md", data=b"one")
    second = await use_case.execute("t1", filename="a.md", data=b"two")
    other_tenant = await use_case.execute("t2", filename="a.md", data=b"one")
    assert second.source.id == first.source.id
    assert second.source.status is SourceStatus.PENDING
    assert other_tenant.source.id != first.source.id
    assert len(documents.sources) == 2


async def test_url_submission_checks_and_reuses_sources() -> None:
    documents, queue = InMemoryDocumentRepository(), InMemoryJobQueue()
    use_case = SubmitUrl(documents=documents, fetcher=FakeWebFetcher(), queue=queue)
    first = await use_case.execute("t1", url="https://shop.example/a", force=True)
    assert first.source.name == "https://shop.example/a"  # the URL when no name is given
    assert first.job.kind == INGEST_URL

    renamed = await use_case.execute("t1", url="https://shop.example/a", name="FAQ page")
    kept = await use_case.execute("t1", url="https://shop.example/a")
    assert renamed.source.id == kept.source.id == first.source.id
    assert renamed.source.name == kept.source.name == "FAQ page"

    with pytest.raises(ValidationFailed):
        await use_case.execute("t1", url="ftp://shop.example/a")
    assert len(queue.jobs) == 3


class YieldingDocuments(InMemoryDocumentRepository):
    """Reads, then yields before returning, like a query whose result arrives later."""

    async def list_sources(self, tenant_id: str) -> list[Source]:
        sources = await super().list_sources(tenant_id)
        await asyncio.sleep(0.01)
        return sources


async def test_double_submit_of_a_new_file_creates_one_source() -> None:
    documents, queue = YieldingDocuments(), InMemoryJobQueue()
    use_case = SubmitUpload(
        documents=documents,
        files=InMemoryFileStore(),
        queue=queue,
        allowed_extensions=[".md"],
        max_bytes=100,
    )
    a, b = await asyncio.gather(
        use_case.execute("t1", filename="a.md", data=b"one"),
        use_case.execute("t1", filename="a.md", data=b"two"),
    )
    assert a.source.id == b.source.id
    assert len(documents.sources) == 1
    assert len(queue.jobs) == 2  # both uploads are still ingested, in order


async def test_double_submit_of_a_new_url_creates_one_source() -> None:
    documents = YieldingDocuments()
    use_case = SubmitUrl(documents=documents, fetcher=FakeWebFetcher(), queue=InMemoryJobQueue())
    a, b = await asyncio.gather(
        use_case.execute("t1", url="https://shop.example/a"),
        use_case.execute("t1", url="https://shop.example/a"),
    )
    assert a.source.id == b.source.id
    assert len(documents.sources) == 1


async def test_blank_name_keeps_the_existing_url_label() -> None:
    use_case = SubmitUrl(
        documents=InMemoryDocumentRepository(), fetcher=FakeWebFetcher(), queue=InMemoryJobQueue()
    )
    await use_case.execute("t1", url="https://shop.example/a", name="FAQ page")
    again = await use_case.execute("t1", url="https://shop.example/a", name="   ")
    assert again.source.name == "FAQ page"
