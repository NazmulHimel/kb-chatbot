"""Use case: queue the jobs that keep the knowledge current.

* **Web pages** (``resync_urls``): one job per tenant fetches all its URL sources, one after
  the other. A job per page would push everything else out of the job list, and would keep a
  fresh upload waiting behind a hundred downloads. The job itself is in
  :mod:`kbbot.application.ingestion.handlers`.
* **Shop schema** (``index_schema``): new and dropped tables, new sample values.

Called by the scheduler for every tenant, and by an admin ("resync now") for their own.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import structlog

from kbbot.application.ingestion.handlers import RESYNC_URLS
from kbbot.application.sql.schema_catalog import INDEX_SCHEMA, SchemaCatalog
from kbbot.core.concurrency import KeyedLock
from kbbot.core.errors import ServiceUnavailable
from kbbot.domain.models import IngestionJob, SourceType
from kbbot.domain.ports import (
    DocumentRepository,
    IngestionJobRepository,
    JobQueuePort,
    TenantRepository,
)

log = structlog.get_logger(__name__)


class Resync:
    """Queue re-sync jobs; nothing is queued if there is nothing to check."""

    def __init__(
        self,
        *,
        tenants: TenantRepository,
        documents: DocumentRepository,
        jobs: IngestionJobRepository,
        queue: JobQueuePort,
        catalog: SchemaCatalog,
        locks: KeyedLock | None = None,
    ) -> None:
        self._tenants = tenants
        self._documents = documents
        self._jobs = jobs
        self._queue = queue
        self._catalog = catalog
        self._locks = KeyedLock() if locks is None else locks

    async def tenant(self, tenant_id: str) -> list[IngestionJob]:
        """Web pages and shop schema of one tenant, now."""
        jobs = (await self.urls(tenant_id), await self.schema(tenant_id))
        return [job for job in jobs if job is not None]

    async def urls(self, tenant_id: str) -> IngestionJob | None:
        """The unfinished job if one is waiting or running; None without URL sources."""
        async with self._locks((RESYNC_URLS, tenant_id)):
            for job in await self._jobs.list_unfinished():
                if (job.tenant_id, job.kind) == (tenant_id, RESYNC_URLS):
                    return job
            sources = await self._documents.list_sources(tenant_id)
            if not any(s.type is SourceType.URL for s in sources):
                return None
            return await self._queue.enqueue(tenant_id=tenant_id, kind=RESYNC_URLS, payload={})

    async def schema(self, tenant_id: str) -> IngestionJob | None:
        """None if there is no shop database."""
        try:
            await self._catalog.tables()
        except ServiceUnavailable as exc:
            log.info("resync.no_shop_database", reason=exc.message)
            return None
        return await self._queue.enqueue(tenant_id=tenant_id, kind=INDEX_SCHEMA, payload={})

    async def all_urls(self) -> None:
        """Web pages of every tenant."""
        await self._every_tenant(self.urls)

    async def all_schemas(self) -> None:
        """Shop schema of every tenant."""
        await self._every_tenant(self.schema)

    async def _every_tenant(
        self, queue_job: Callable[[str], Awaitable[IngestionJob | None]]
    ) -> None:
        for tenant in await self._tenants.list_all():
            try:
                await queue_job(tenant.id)
            except Exception as exc:  # the other tenants still get theirs
                log.error("resync.not_queued", tenant_id=tenant.id, exc_info=exc)
