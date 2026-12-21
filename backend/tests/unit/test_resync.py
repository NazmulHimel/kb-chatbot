from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta
from typing import Any, cast

import pytest
import structlog

from kbbot.application.ingestion.handlers import INGEST_URL, RESYNC_URLS
from kbbot.application.learning import resync as resync_module
from kbbot.application.learning.resync import Resync
from kbbot.application.sql.schema_catalog import INDEX_SCHEMA, SchemaCatalog
from kbbot.core.errors import ServiceUnavailable
from kbbot.domain.models import IngestionJob, JobStatus, Source, SourceType, Tenant
from kbbot.infrastructure.jobs import scheduler as scheduler_module
from kbbot.infrastructure.jobs.scheduler import PeriodicScheduler
from tests.fakes import (
    InMemoryDocumentRepository,
    InMemoryIngestionJobRepository,
    InMemoryTenantRepository,
)


class StubCatalog:
    error: Exception | None = None

    async def tables(self) -> dict[str, Any]:
        if self.error:
            raise self.error
        return {}


class Queue:
    """Saves jobs like the real queue, but never runs them."""

    def __init__(self, jobs: InMemoryIngestionJobRepository) -> None:
        self.jobs = jobs
        self.broken_for: str | None = None

    async def enqueue(self, *, tenant_id: str, kind: str, **_: Any) -> IngestionJob:
        if tenant_id == self.broken_for:
            raise RuntimeError("database is locked")
        await asyncio.sleep(0)
        job = IngestionJob(tenant_id=tenant_id, kind=kind)
        await self.jobs.save(job)
        return job

    async def get(self, tenant_id: str, job_id: str) -> IngestionJob | None:
        return await self.jobs.get(tenant_id, job_id)


class World:
    def __init__(self) -> None:
        self.tenants = InMemoryTenantRepository()
        self.documents = InMemoryDocumentRepository()
        self.jobs = InMemoryIngestionJobRepository()
        self.queue = Queue(self.jobs)
        self.catalog = StubCatalog()
        self.resync = Resync(
            tenants=self.tenants,
            documents=self.documents,
            jobs=self.jobs,
            queue=self.queue,
            catalog=cast(SchemaCatalog, self.catalog),
        )

    async def tenant(self, tenant_id: str, *kinds: SourceType) -> None:
        await self.tenants.add(Tenant(id=tenant_id, name=tenant_id))
        for kind in kinds:
            source = Source(tenant_id=tenant_id, type=kind, name="s", uri="https://a.example/")
            await self.documents.save_source(source)

    @property
    def queued(self) -> list[tuple[str, str]]:
        return [(j.tenant_id, j.kind) for j in self.jobs.items.values()]


@pytest.fixture
def world() -> World:
    return World()


async def test_one_job_for_all_pages_and_one_for_the_schema(world: World) -> None:
    await world.tenant("a", SourceType.URL, SourceType.URL, SourceType.UPLOAD)
    jobs = await world.resync.tenant("a")
    assert [j.kind for j in jobs] == [RESYNC_URLS, INDEX_SCHEMA]
    assert world.queued == [("a", RESYNC_URLS), ("a", INDEX_SCHEMA)]


async def test_nothing_is_queued_for_nothing(world: World) -> None:
    await world.tenant("a", SourceType.UPLOAD, SourceType.HF_DATASET)
    world.catalog.error = ServiceUnavailable("no shop.db")
    assert await world.resync.tenant("a") == []
    assert world.queued == []


@pytest.mark.parametrize("status", [JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.SUCCEEDED])
async def test_an_unfinished_page_check_is_not_started_twice(
    world: World, status: JobStatus
) -> None:
    await world.tenant("a", SourceType.URL)
    await world.jobs.save(IngestionJob(tenant_id="b", kind=RESYNC_URLS))
    await world.jobs.save(IngestionJob(tenant_id="a", kind=INGEST_URL))
    earlier = IngestionJob(tenant_id="a", kind=RESYNC_URLS, status=status)
    await world.jobs.save(earlier)
    job = await world.resync.urls("a")
    assert job is not None
    assert (job.id == earlier.id) is (status is not JobStatus.SUCCEEDED)


async def test_two_clicks_at_once_start_one_page_check(world: World) -> None:
    await world.tenant("a", SourceType.URL)
    first, second = await asyncio.gather(world.resync.urls("a"), world.resync.urls("a"))
    assert first == second
    assert world.queued == [("a", RESYNC_URLS)]


async def test_every_tenant_gets_its_jobs_even_if_one_fails(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = structlog.testing.CapturingLogger()
    monkeypatch.setattr(resync_module, "log", log)
    for tenant in ("a", "b", "c"):
        await world.tenant(tenant, SourceType.URL)
    world.queue.broken_for = "b"
    await world.resync.all_urls()
    await world.resync.all_schemas()
    assert world.queued == [(t, k) for k in (RESYNC_URLS, INDEX_SCHEMA) for t in ("a", "c")]
    failed = [c.kwargs["tenant_id"] for c in log.calls if c.args == ("resync.not_queued",)]
    assert failed == ["b", "b"]


# --------------------------------------------------------------------------- scheduler


def seconds(value: float) -> timedelta:
    return timedelta(seconds=value)


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110 - the condition is a plain list
            await asyncio.sleep(0.01)


async def test_work_runs_again_and_again_even_after_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = structlog.testing.CapturingLogger()
    monkeypatch.setattr(scheduler_module, "log", log)
    runs: list[str] = []

    async def work() -> None:
        runs.append("work")
        raise RuntimeError("no network")

    async def rare() -> None:
        runs.append("rare")

    scheduler = PeriodicScheduler()
    scheduler.every(seconds(0.05), work, name="often", first_after=seconds(0.01))
    scheduler.every(timedelta(hours=24), rare, name="daily", first_after=seconds(0.02))
    scheduler.start()
    try:
        await until(lambda: runs.count("work") >= 3)
    finally:
        scheduler.stop()
    assert runs.count("rare") == 1  # soon after the start, not only after 24 hours
    assert "schedule.failed" in [c.args[0] for c in log.calls]


async def test_a_slow_run_is_not_started_twice_and_stop_cancels_it() -> None:
    started, cancelled = 0, asyncio.Event()

    async def slow() -> None:
        nonlocal started
        started += 1
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    scheduler = PeriodicScheduler()
    scheduler.every(seconds(0.02), slow, name="slow", first_after=seconds(0))
    scheduler.start()
    await until(lambda: started == 1)
    await asyncio.sleep(0.1)
    assert started == 1
    scheduler.stop()
    async with asyncio.timeout(5):
        await cancelled.wait()
    await asyncio.sleep(0.05)
    assert started == 1
    scheduler.stop()  # harmless


def test_stop_without_start() -> None:
    PeriodicScheduler().stop()
