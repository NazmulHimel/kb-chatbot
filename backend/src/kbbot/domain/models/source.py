"""Knowledge sources and ingestion jobs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from kbbot.domain.ids import new_id
from kbbot.domain.models.common import Metadata, freeze, require, utcnow


class SourceType(StrEnum):
    """Where documents come from."""

    UPLOAD = "upload"
    URL = "url"
    HF_DATASET = "hf_dataset"
    DB_SCHEMA = "db_schema"


class SourceStatus(StrEnum):
    """Sync state of a source."""

    PENDING = "pending"
    SYNCING = "syncing"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True, slots=True, kw_only=True)
class Source:
    """A place documents are ingested from (file upload, URL, dataset, DB schema)."""

    tenant_id: str
    type: SourceType
    name: str
    uri: str | None = None
    status: SourceStatus = SourceStatus.PENDING
    metadata: Metadata = field(default_factory=freeze)
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        require(bool(self.name.strip()), "Source name must not be empty")
        require(self.type is not SourceType.URL or bool(self.uri), "URL sources need a uri")


class JobStatus(StrEnum):
    """Lifecycle of a background ingestion job."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True, slots=True, kw_only=True)
class JobCounts:
    """Progress counters reported by an ingestion job."""

    documents_seen: int = 0
    documents_ingested: int = 0
    documents_skipped: int = 0
    chunks_written: int = 0
    documents_failed: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class IngestionJob:
    """A background job that ingests one source or document."""

    tenant_id: str
    kind: str
    source_id: str | None = None
    status: JobStatus = JobStatus.QUEUED
    counts: JobCounts = field(default_factory=JobCounts)
    error: str | None = None
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    @property
    def finished(self) -> bool:
        """True once the job has succeeded or failed."""
        return self.status in (JobStatus.SUCCEEDED, JobStatus.FAILED)
