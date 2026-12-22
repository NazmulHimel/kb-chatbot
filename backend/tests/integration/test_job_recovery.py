"""Startup fails jobs (and frees sources) that a previous process left unfinished."""

import asyncio

from fastapi.testclient import TestClient

from kbbot.application.ingestion.handlers import INGEST_UPLOAD, INGEST_URL, RESYNC_URLS
from kbbot.application.sql.schema_catalog import INDEX_SCHEMA
from kbbot.core.config import Settings
from kbbot.core.container import build_container
from kbbot.domain.models import IngestionJob, JobStatus, Source, SourceStatus, SourceType
from kbbot.infrastructure.jobs.asyncio_queue import INTERRUPTED_BY_RESTART
from kbbot.main import create_app
from tests.helpers import sign_in


async def _leave_unfinished_work(settings: Settings) -> tuple[Source, IngestionJob]:
    container = await build_container(settings)
    try:
        source = Source(
            tenant_id="demo", type=SourceType.UPLOAD, name="faq.md", status=SourceStatus.SYNCING
        )
        await container.documents.save_source(source)
        job = IngestionJob(
            tenant_id="demo", kind=INGEST_UPLOAD, source_id=source.id, status=JobStatus.RUNNING
        )
        await container.jobs.save(job)
        return source, job
    finally:
        await container.aclose()


async def test_container_registers_job_kinds_and_shares_document_locks(
    migrated_settings: Settings,
) -> None:
    container = await build_container(migrated_settings)
    try:
        assert container.job_queue.kinds == {
            INGEST_UPLOAD,
            INGEST_URL,
            RESYNC_URLS,
            INDEX_SCHEMA,
        }
        shared = container.document_locks
        assert container.ingest_document._locks is shared
        assert container.delete_document._locks is shared
    finally:
        await container.aclose()


def test_startup_fails_interrupted_jobs_and_releases_sources(
    migrated_settings: Settings,
) -> None:
    source, job = asyncio.run(_leave_unfinished_work(migrated_settings))

    with TestClient(create_app(migrated_settings)) as client:
        sign_in(client)
        container = client.app.state.container  # type: ignore[attr-defined]
        stored_job = client.portal.call(container.jobs.get, "demo", job.id)
        stored_source = client.portal.call(container.documents.get_source, "demo", source.id)

    assert stored_job is not None
    assert stored_job.status is JobStatus.FAILED
    assert stored_job.error == INTERRUPTED_BY_RESTART
    assert stored_source is not None
    assert stored_source.status is SourceStatus.FAILED
