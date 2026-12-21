"""Request and response schemas for sources, documents and ingestion jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from kbbot.domain.models import (
    Document,
    IngestionJob,
    JobStatus,
    Source,
    SourceStatus,
    SourceType,
)


class JobCountsOut(BaseModel):
    """Progress counters of a job."""

    documents_seen: int
    documents_ingested: int
    documents_skipped: int
    documents_failed: int = Field(description="Pages a re-sync could not update")
    chunks_written: int


class JobOut(BaseModel):
    """A background ingestion job. Poll ``GET /jobs/{id}`` until ``finished`` is true."""

    id: str
    kind: str
    status: JobStatus
    finished: bool
    source_id: str | None
    counts: JobCountsOut
    error: str | None = Field(description="Why the job failed (only when status is failed)")
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, job: IngestionJob) -> JobOut:
        return cls(
            id=job.id,
            kind=job.kind,
            status=job.status,
            finished=job.finished,
            source_id=job.source_id,
            counts=JobCountsOut(
                documents_seen=job.counts.documents_seen,
                documents_ingested=job.counts.documents_ingested,
                documents_skipped=job.counts.documents_skipped,
                documents_failed=job.counts.documents_failed,
                chunks_written=job.counts.chunks_written,
            ),
            error=job.error,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )


class JobList(BaseModel):
    """The tenant's most recent jobs, newest first."""

    items: list[JobOut]


class SourceOut(BaseModel):
    """Where documents come from: an uploaded file or a web page."""

    id: str
    type: SourceType
    name: str
    uri: str | None
    status: SourceStatus
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, source: Source) -> SourceOut:
        return cls(
            id=source.id,
            type=source.type,
            name=source.name,
            uri=source.uri,
            status=source.status,
            created_at=source.created_at,
            updated_at=source.updated_at,
        )


class SourceList(BaseModel):
    """All sources of the tenant."""

    items: list[SourceOut]


class SubmissionOut(BaseModel):
    """Returned with 202 Accepted: ingestion runs in the background."""

    source: SourceOut
    job: JobOut


class UrlSubmission(BaseModel):
    """A web page to ingest."""

    url: str = Field(min_length=1, max_length=2048, examples=["https://shop.example/help/returns"])
    name: str | None = Field(default=None, max_length=255, description="Label for the admin UI")
    force: bool = Field(default=False, description="Re-ingest even if the content is unchanged")


class DocumentOut(BaseModel):
    """An ingested document."""

    id: str
    source_id: str
    title: str
    uri: str
    chunks: int
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, document: Document, chunks: int) -> DocumentOut:
        return cls(
            id=document.id,
            source_id=document.source_id,
            title=document.title,
            uri=document.uri,
            chunks=chunks,
            metadata=dict(document.metadata),
            created_at=document.created_at,
            updated_at=document.updated_at,
        )


class DocumentList(BaseModel):
    """The tenant's documents, most recently updated first."""

    items: list[DocumentOut]
