"""In-process background jobs: asyncio tasks with state kept in the ``ingestion_jobs`` table.

Implements :class:`~kbbot.domain.ports.JobQueuePort`. Jobs live only in this process: a
restart loses queued and running work, so :meth:`AsyncioJobQueue.recover` marks such jobs
failed at startup and users can submit them again. Celery or arq can replace this class
behind the same port when ingestion needs more than one process.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import asdict, replace
from typing import Any

import structlog

from kbbot.core.errors import DomainError, ServiceUnavailable, ValidationFailed
from kbbot.domain.models import IngestionJob, JobStatus, utcnow
from kbbot.domain.ports import IngestionJobRepository, JobHandler

log = structlog.get_logger(__name__)

INTERRUPTED_BY_RESTART = "Interrupted by a server restart; please submit it again."
INTERRUPTED_BY_SHUTDOWN = "Interrupted by a server shutdown; please submit it again."


def job_error_message(exc: BaseException) -> str:
    """What users see for a failed job: domain messages as-is, nothing internal otherwise."""
    if isinstance(exc, DomainError):
        return exc.message or exc.code
    return f"Unexpected error ({type(exc).__name__}). See the server logs."


class AsyncioJobQueue:
    """Runs registered handlers as asyncio tasks, at most ``max_concurrency`` at a time.

    A handler receives the job (status ``running``) and its payload and returns the job with
    updated counts; the queue saves every status change. Payloads stay in memory only.
    """

    def __init__(
        self,
        jobs: IngestionJobRepository,
        *,
        max_concurrency: int,
        handlers: Mapping[str, JobHandler] | None = None,
    ) -> None:
        if max_concurrency <= 0:
            raise ValidationFailed("max_concurrency must be > 0")
        self._jobs = jobs
        self._handlers: dict[str, JobHandler] = dict(handlers or {})
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._closed = False

    def register(self, kind: str, handler: JobHandler) -> None:
        """Make jobs of ``kind`` run ``handler``."""
        self._handlers[kind] = handler

    @property
    def kinds(self) -> frozenset[str]:
        """Registered job kinds."""
        return frozenset(self._handlers)

    @property
    def active(self) -> int:
        """Jobs queued or running in this process."""
        return len(self._tasks)

    async def enqueue(
        self,
        *,
        tenant_id: str,
        kind: str,
        payload: Mapping[str, Any],
        source_id: str | None = None,
    ) -> IngestionJob:
        if self._closed:
            raise ServiceUnavailable("The server is shutting down; try again shortly")
        handler = self._handlers.get(kind)
        if handler is None:
            raise ValidationFailed(f"Unknown job kind: {kind}")
        job = IngestionJob(tenant_id=tenant_id, kind=kind, source_id=source_id)
        await self._jobs.save(job)
        task = asyncio.create_task(self._run(job, handler, dict(payload)), name=f"job-{job.id}")
        self._tasks[job.id] = task
        task.add_done_callback(lambda _: self._tasks.pop(job.id, None))
        log.info("job.queued", job_id=job.id, kind=kind, tenant_id=tenant_id)
        return job

    async def get(self, tenant_id: str, job_id: str) -> IngestionJob | None:
        return await self._jobs.get(tenant_id, job_id)

    async def recover(self) -> list[IngestionJob]:
        """Mark jobs left queued/running by an earlier process failed; returns them."""
        interrupted = []
        for job in await self._jobs.list_unfinished():
            if job.id in self._tasks:  # still running here
                continue
            failed = _with_status(job, JobStatus.FAILED, error=INTERRUPTED_BY_RESTART)
            await self._jobs.save(failed)
            interrupted.append(failed)
        if interrupted:
            log.warning("jobs.interrupted_by_restart", count=len(interrupted))
        return interrupted

    async def join(self) -> None:
        """Wait until every job queued so far has finished (used by tests and scripts)."""
        while self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def aclose(self) -> None:
        """Stop accepting jobs, cancel the running ones and wait for them to record it."""
        self._closed = True
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # ------------------------------------------------------------------ running

    async def _run(self, job: IngestionJob, handler: JobHandler, payload: dict[str, Any]) -> None:
        structlog.contextvars.bind_contextvars(job_id=job.id, tenant_id=job.tenant_id)
        current = job
        try:
            async with self._semaphore:
                current = _with_status(job, JobStatus.RUNNING)
                await self._jobs.save(current)
                log.info("job.started", kind=job.kind)
                result = await handler(current, payload)
                current = _with_status(result, JobStatus.SUCCEEDED)
                await self._jobs.save(current)
                log.info("job.succeeded", kind=job.kind, **asdict(current.counts))
        except asyncio.CancelledError:
            await self._save_quietly(
                _with_status(current, JobStatus.FAILED, error=INTERRUPTED_BY_SHUTDOWN)
            )
            raise
        except Exception as exc:
            if isinstance(exc, DomainError):
                log.warning("job.failed", kind=job.kind, code=exc.code, error=exc.message)
            else:
                log.exception("job.failed", kind=job.kind, error_type=type(exc).__name__)
            await self._save_quietly(
                _with_status(current, JobStatus.FAILED, error=job_error_message(exc))
            )

    async def _save_quietly(self, job: IngestionJob) -> None:
        """Record a final status; if the DB is unavailable, the next startup's recover() does."""
        try:
            await self._jobs.save(job)
        except Exception:
            log.exception("job.status_not_saved", job_id=job.id, status=job.status.value)


def _with_status(job: IngestionJob, status: JobStatus, *, error: str | None = None) -> IngestionJob:
    return replace(job, status=status, error=error, updated_at=utcnow())
