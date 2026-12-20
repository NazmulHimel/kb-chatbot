import asyncio
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import pytest

from kbbot.core.errors import NotFound, ServiceUnavailable, ValidationFailed
from kbbot.domain.models import IngestionJob, JobCounts, JobStatus
from kbbot.infrastructure.jobs.asyncio_queue import (
    INTERRUPTED_BY_RESTART,
    INTERRUPTED_BY_SHUTDOWN,
    AsyncioJobQueue,
)
from tests.fakes import InMemoryIngestionJobRepository


async def count_chunks(job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
    return replace(job, counts=JobCounts(documents_seen=1, chunks_written=payload["chunks"]))


def make_queue(**handlers: Any) -> tuple[AsyncioJobQueue, InMemoryIngestionJobRepository]:
    repo = InMemoryIngestionJobRepository()
    return AsyncioJobQueue(repo, max_concurrency=2, handlers=handlers), repo


async def test_job_is_saved_queued_then_runs_to_success() -> None:
    queue, repo = make_queue(count=count_chunks)
    job = await queue.enqueue(tenant_id="t1", kind="count", payload={"chunks": 4}, source_id=None)
    assert job.status is JobStatus.QUEUED
    assert (await repo.get("t1", job.id)) is not None  # persisted before it runs

    await queue.join()
    done = await queue.get("t1", job.id)
    assert done is not None
    assert done.status is JobStatus.SUCCEEDED
    assert done.counts.chunks_written == 4
    assert done.error is None
    assert done.updated_at >= job.updated_at
    assert await queue.get("t2", job.id) is None  # tenant-scoped
    assert queue.active == 0


async def test_handler_sees_running_status() -> None:
    seen: list[JobStatus] = []

    async def spy(job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
        seen.append(job.status)
        return job

    queue, _ = make_queue(spy=spy)
    await queue.enqueue(tenant_id="t1", kind="spy", payload={})
    await queue.join()
    assert seen == [JobStatus.RUNNING]


async def test_domain_error_message_is_shown_and_internal_errors_are_hidden() -> None:
    async def gone(job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
        raise NotFound("Page not found (HTTP 404): https://shop.example/faq")

    async def crash(job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
        raise RuntimeError("password=hunter2 in a stack trace")

    queue, _ = make_queue(gone=gone, crash=crash)
    a = await queue.enqueue(tenant_id="t1", kind="gone", payload={})
    b = await queue.enqueue(tenant_id="t1", kind="crash", payload={})
    await queue.join()

    failed_a = await queue.get("t1", a.id)
    failed_b = await queue.get("t1", b.id)
    assert failed_a is not None
    assert failed_b is not None
    assert failed_a.status is failed_b.status is JobStatus.FAILED
    assert failed_a.error == "Page not found (HTTP 404): https://shop.example/faq"
    assert failed_b.error is not None
    assert "RuntimeError" in failed_b.error
    assert "hunter2" not in failed_b.error


async def test_unknown_kind_is_rejected_without_saving() -> None:
    queue, repo = make_queue()
    with pytest.raises(ValidationFailed, match="Unknown job kind"):
        await queue.enqueue(tenant_id="t1", kind="nope", payload={})
    assert repo.items == {}


async def test_at_most_max_concurrency_jobs_run_at_once() -> None:
    running = 0
    peak = 0

    async def slow(job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return job

    queue, repo = make_queue(slow=slow)
    for _ in range(6):
        await queue.enqueue(tenant_id="t1", kind="slow", payload={})
    await queue.join()
    assert peak == 2
    assert all(j.status is JobStatus.SUCCEEDED for j in repo.items.values())


async def test_payload_is_copied_at_enqueue() -> None:
    queue, _ = make_queue(count=count_chunks)
    payload = {"chunks": 1}
    job = await queue.enqueue(tenant_id="t1", kind="count", payload=payload)
    payload["chunks"] = 99
    await queue.join()
    done = await queue.get("t1", job.id)
    assert done is not None
    assert done.counts.chunks_written == 1


async def test_aclose_cancels_running_and_queued_jobs_and_records_it() -> None:
    started = asyncio.Event()

    async def forever(job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
        started.set()
        await asyncio.sleep(3600)
        return job

    queue, repo = make_queue(forever=forever)
    jobs = [await queue.enqueue(tenant_id="t1", kind="forever", payload={}) for _ in range(3)]
    await started.wait()
    await queue.aclose()

    for job in jobs:  # two were running, one still waited for a slot
        stored = await repo.get("t1", job.id)
        assert stored is not None
        assert stored.status is JobStatus.FAILED
        assert stored.error == INTERRUPTED_BY_SHUTDOWN
    with pytest.raises(ServiceUnavailable):
        await queue.enqueue(tenant_id="t1", kind="forever", payload={})


async def test_recover_fails_jobs_of_a_previous_process_only() -> None:
    release = asyncio.Event()

    async def wait(job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
        await release.wait()
        return job

    queue, repo = make_queue(wait=wait)
    stale_running = IngestionJob(tenant_id="t1", kind="wait", status=JobStatus.RUNNING)
    stale_queued = IngestionJob(tenant_id="t2", kind="wait")
    finished = IngestionJob(tenant_id="t1", kind="wait", status=JobStatus.SUCCEEDED)
    for job in (stale_running, stale_queued, finished):
        await repo.save(job)
    live = await queue.enqueue(tenant_id="t1", kind="wait", payload={})

    interrupted = await queue.recover()
    assert {j.id for j in interrupted} == {stale_running.id, stale_queued.id}
    assert all(j.error == INTERRUPTED_BY_RESTART for j in interrupted)
    assert repo.items[finished.id].status is JobStatus.SUCCEEDED
    assert not repo.items[live.id].finished  # this process's job keeps running

    release.set()
    await queue.join()
    assert repo.items[live.id].status is JobStatus.SUCCEEDED


async def test_failure_to_save_final_status_is_logged_not_raised() -> None:
    class FlakyRepo(InMemoryIngestionJobRepository):
        async def save(self, job: IngestionJob) -> None:
            if job.status is JobStatus.SUCCEEDED:
                raise OSError("disk full")
            await super().save(job)

    repo = FlakyRepo()
    queue = AsyncioJobQueue(repo, max_concurrency=1, handlers={"count": count_chunks})
    job = await queue.enqueue(tenant_id="t1", kind="count", payload={"chunks": 1})
    await queue.join()
    stored = repo.items[job.id]
    assert stored.status is JobStatus.FAILED  # saving success failed → recorded as failed
    assert stored.error is not None
    assert "OSError" in stored.error


def test_max_concurrency_must_be_positive() -> None:
    with pytest.raises(ValidationFailed):
        AsyncioJobQueue(InMemoryIngestionJobRepository(), max_concurrency=0)
