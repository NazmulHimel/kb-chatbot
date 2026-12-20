"""Background job handlers for ingestion: an uploaded file and a web page.

Job payloads (built by the API in 6.5):

* ``ingest_upload``: ``file_key`` (from :func:`upload_key`), ``filename``, optional
  ``content_type``, ``title``, ``force``. The document uri is ``upload://<filename>``, so
  uploading a file with the same name again updates that document.
* ``ingest_url``: optional ``force``. The URL is the source's ``uri`` and also the document
  uri. A page that is gone (HTTP 404/410) has its document deleted and the job fails.

Each handler marks its source ``syncing`` and then ``ready`` or ``failed``.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import replace
from pathlib import PurePosixPath
from typing import Any, TypeVar
from urllib.parse import unquote, urlsplit

import structlog

from kbbot.application.ingestion.delete_document import DeleteDocument
from kbbot.application.ingestion.ingest_document import (
    IngestDocument,
    IngestRequest,
    IngestResult,
    IngestStatus,
)
from kbbot.core.errors import NotFound, ValidationFailed
from kbbot.domain.models import IngestionJob, JobCounts, Source, SourceStatus, SourceType, utcnow
from kbbot.domain.ports import DocumentRepository, FileStorePort, JobHandler, WebFetcherPort

log = structlog.get_logger(__name__)

INGEST_UPLOAD = "ingest_upload"
INGEST_URL = "ingest_url"

_EXTENSION = re.compile(r"^\.[a-z0-9]{1,10}$")
T = TypeVar("T")


def upload_key(tenant_id: str, source_id: str, filename: str) -> str:
    """Where an upload is stored. The user's file name is kept out of the path entirely."""
    extension = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
    return f"{tenant_id}/{source_id}/original{extension if _EXTENSION.match(extension) else ''}"


def filename_from_url(url: str) -> str:
    """A file name for the parser: the last path segment, or the host for a site root."""
    parts = urlsplit(url)
    segment = unquote(parts.path.rstrip("/").rsplit("/", 1)[-1])
    return segment or parts.hostname or "page"


class IngestionHandlers:
    """The job handlers; ports are passed as factories so the latest wiring is always used."""

    def __init__(
        self,
        *,
        ingest: Callable[[], IngestDocument],
        delete: Callable[[], DeleteDocument],
        documents: DocumentRepository,
        files: FileStorePort,
        fetcher: WebFetcherPort,
    ) -> None:
        self._ingest = ingest
        self._delete = delete
        self._documents = documents
        self._files = files
        self._fetcher = fetcher

    def as_mapping(self) -> dict[str, JobHandler]:
        """Job kind → handler, for registering with a job queue."""
        return {INGEST_UPLOAD: self.ingest_upload, INGEST_URL: self.ingest_url}

    async def ingest_upload(self, job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
        """Ingest a stored upload."""
        source = await self._source(job, SourceType.UPLOAD)
        filename = _text(payload, "filename")
        key = _text(payload, "file_key")

        async def run() -> IngestResult:
            data = await self._files.read(key)
            return await self._ingest().execute(
                IngestRequest(
                    tenant_id=job.tenant_id,
                    source_id=source.id,
                    uri=f"upload://{filename}",
                    filename=filename,
                    data=data,
                    content_type=_optional_text(payload, "content_type"),
                    title=_optional_text(payload, "title"),
                    force=bool(payload.get("force", False)),
                )
            )

        return _with_result(job, await self._syncing(source, run))

    async def ingest_url(self, job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
        """Fetch the source's URL and ingest the page."""
        source = await self._source(job, SourceType.URL)
        url = source.uri or ""

        async def run() -> IngestResult:
            try:
                page = await self._fetcher.fetch(url)
            except NotFound:
                await self._forget(job.tenant_id, url)
                raise
            metadata = {"final_url": page.final_url} if page.final_url != url else {}
            return await self._ingest().execute(
                IngestRequest(
                    tenant_id=job.tenant_id,
                    source_id=source.id,
                    uri=url,
                    filename=filename_from_url(page.final_url),
                    data=page.content,
                    content_type=page.content_type,
                    metadata=metadata,
                    force=bool(payload.get("force", False)),
                )
            )

        return _with_result(job, await self._syncing(source, run))

    async def release_sources(self, jobs: Iterable[IngestionJob]) -> None:
        """After a restart: sources left ``syncing`` by interrupted jobs become ``failed``."""
        for job in jobs:
            if job.source_id is None:
                continue
            source = await self._documents.get_source(job.tenant_id, job.source_id)
            if source is not None and source.status is SourceStatus.SYNCING:
                await self._set_status(source, SourceStatus.FAILED)

    # ------------------------------------------------------------------ helpers

    async def _source(self, job: IngestionJob, expected: SourceType) -> Source:
        if job.source_id is None:
            raise ValidationFailed(f"A {job.kind} job needs a source")
        source = await self._documents.get_source(job.tenant_id, job.source_id)
        if source is None:
            raise NotFound(f"Source {job.source_id} not found")
        if source.type is not expected:
            raise ValidationFailed(f"Source {source.id} is a {source.type} source, not {expected}")
        return source

    async def _syncing(self, source: Source, work: Callable[[], Awaitable[T]]) -> T:
        await self._set_status(source, SourceStatus.SYNCING)
        try:
            result = await work()
        except BaseException:
            await self._set_status_quietly(source, SourceStatus.FAILED)
            raise
        await self._set_status(source, SourceStatus.READY)
        return result

    async def _forget(self, tenant_id: str, uri: str) -> None:
        """The page is gone: stop answering from it."""
        document = await self._documents.get_document_by_uri(tenant_id, uri)
        if document is not None:
            await self._delete().execute(tenant_id, document.id)
            log.info("ingest.page_gone", document_id=document.id, uri=uri)

    async def _set_status(self, source: Source, status: SourceStatus) -> None:
        await self._documents.save_source(replace(source, status=status, updated_at=utcnow()))

    async def _set_status_quietly(self, source: Source, status: SourceStatus) -> None:
        try:
            await self._set_status(source, status)
        except Exception:
            log.exception("source.status_not_saved", source_id=source.id, status=status.value)


def _with_result(job: IngestionJob, result: IngestResult) -> IngestionJob:
    ingested = result.status is IngestStatus.INGESTED
    counts = JobCounts(
        documents_seen=job.counts.documents_seen + 1,
        documents_ingested=job.counts.documents_ingested + int(ingested),
        documents_skipped=job.counts.documents_skipped + int(not ingested),
        chunks_written=job.counts.chunks_written + (result.chunks if ingested else 0),
    )
    return replace(job, counts=counts)


def _text(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValidationFailed(f"Job payload is missing {key!r}")
    return value


def _optional_text(payload: Mapping[str, Any], key: str) -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) and value.strip() else None
