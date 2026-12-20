"""Use cases: accept an upload or a URL and queue its ingestion (the HTTP request returns at once).

A source is reused when the same file name is uploaded again, or the same URL submitted again,
so re-submitting updates the existing source and document instead of piling up copies. The
find-or-create runs under a lock per name (or URL), so a double submit cannot create two.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

import structlog

from kbbot.application.ingestion.handlers import INGEST_UPLOAD, INGEST_URL
from kbbot.application.ingestion.uploads import upload_key
from kbbot.core.concurrency import KeyedLock
from kbbot.core.errors import PayloadTooLarge, ValidationFailed
from kbbot.domain.models import IngestionJob, Source, SourceStatus, SourceType, utcnow
from kbbot.domain.ports import DocumentRepository, FileStorePort, JobQueuePort, WebFetcherPort

log = structlog.get_logger(__name__)

MAX_NAME_CHARS = 255


@dataclass(frozen=True, slots=True, kw_only=True)
class Submission:
    """The source that will be ingested and the job doing it."""

    source: Source
    job: IngestionJob


def clean_filename(filename: str) -> str:
    """The base name of an uploaded file (browsers may send a full Windows path)."""
    name = PurePosixPath(filename.replace("\\", "/")).name.strip()
    if not name or name in {".", ".."}:
        raise ValidationFailed("The uploaded file needs a name")
    if len(name) > MAX_NAME_CHARS or any(ord(c) < 32 for c in name):
        raise ValidationFailed("The file name is too long or contains control characters")
    return name


class SubmitUpload:
    """Validate and store an uploaded file, then queue its ingestion."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        files: FileStorePort,
        queue: JobQueuePort,
        allowed_extensions: Iterable[str],
        max_bytes: int,
        locks: KeyedLock | None = None,
    ) -> None:
        self._documents = documents
        self._files = files
        self._queue = queue
        self._extensions = frozenset(e.lower() for e in allowed_extensions)
        self._max_bytes = max_bytes
        self._locks = KeyedLock() if locks is None else locks

    async def execute(
        self,
        tenant_id: str,
        *,
        filename: str,
        data: bytes,
        content_type: str | None = None,
        title: str | None = None,
        force: bool = False,
    ) -> Submission:
        """Raise ``ValidationFailed`` (or ``PayloadTooLarge``) for a file that is not accepted."""
        name = clean_filename(filename)
        extension = PurePosixPath(name).suffix.lower()
        if extension not in self._extensions:
            allowed = ", ".join(sorted(self._extensions))
            raise ValidationFailed(
                f"Files of type {extension or '(none)'} are not accepted ({allowed})"
            )
        if not data:
            raise ValidationFailed(f"{name} is empty")
        if len(data) > self._max_bytes:
            raise PayloadTooLarge(f"{name} is larger than the limit of {self._max_bytes:,} bytes")

        async with self._locks(("source", tenant_id, SourceType.UPLOAD, name)):
            source = await self._source(tenant_id, name)
            key = upload_key(tenant_id, source.id, name)
            await self._files.save(key, data)
            payload = {
                "file_key": key,
                "filename": name,
                "content_type": content_type,
                "title": title,
                "force": force,
            }
            job = await self._queue.enqueue(
                tenant_id=tenant_id, kind=INGEST_UPLOAD, payload=payload, source_id=source.id
            )
        log.info("upload.accepted", source_id=source.id, job_id=job.id, bytes=len(data))
        return Submission(source=source, job=job)

    async def _source(self, tenant_id: str, name: str) -> Source:
        existing = next(
            (
                s
                for s in await self._documents.list_sources(tenant_id)
                if s.type is SourceType.UPLOAD and s.name == name
            ),
            None,
        )
        source = (
            Source(tenant_id=tenant_id, type=SourceType.UPLOAD, name=name)
            if existing is None
            else replace(existing, status=SourceStatus.PENDING, updated_at=utcnow())
        )
        await self._documents.save_source(source)
        return source


class SubmitUrl:
    """Check a URL (scheme, public address) and queue fetching and ingesting it."""

    def __init__(
        self,
        *,
        documents: DocumentRepository,
        fetcher: WebFetcherPort,
        queue: JobQueuePort,
        locks: KeyedLock | None = None,
    ) -> None:
        self._documents = documents
        self._fetcher = fetcher
        self._queue = queue
        self._locks = KeyedLock() if locks is None else locks

    async def execute(
        self, tenant_id: str, *, url: str, name: str | None = None, force: bool = False
    ) -> Submission:
        """Raise ``ValidationFailed`` for a URL that may not be fetched."""
        normalised = await self._fetcher.check(url)
        given_name = (name or "").strip()[:MAX_NAME_CHARS]
        async with self._locks(("source", tenant_id, SourceType.URL, normalised)):
            existing = next(
                (
                    s
                    for s in await self._documents.list_sources(tenant_id)
                    if s.type is SourceType.URL and s.uri == normalised
                ),
                None,
            )
            if existing is None:
                source = Source(
                    tenant_id=tenant_id,
                    type=SourceType.URL,
                    name=given_name or normalised[:MAX_NAME_CHARS],
                    uri=normalised,
                )
            else:
                source = replace(
                    existing,
                    name=given_name or existing.name,
                    status=SourceStatus.PENDING,
                    updated_at=utcnow(),
                )
            await self._documents.save_source(source)
            job = await self._queue.enqueue(
                tenant_id=tenant_id, kind=INGEST_URL, payload={"force": force}, source_id=source.id
            )
        log.info("url.accepted", source_id=source.id, job_id=job.id)
        return Submission(source=source, job=job)
