"""Run coroutines at fixed intervals inside the app's event loop (APScheduler)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler

log = structlog.get_logger(__name__)


class PeriodicScheduler:
    """Work is only triggered here; anything long should go into the job queue.

    A run that is missed (the computer slept) is made up for once, and a run that is still
    going is never started a second time. Each app process has its own scheduler: run one.
    """

    def __init__(self) -> None:
        self._scheduler = AsyncIOScheduler(
            timezone=UTC,
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": None},
        )

    def every(
        self,
        interval: timedelta,
        work: Callable[[], Awaitable[None]],
        *,
        name: str,
        first_after: timedelta,
    ) -> None:
        """Run ``work`` every ``interval``, for the first time ``first_after`` from now. If it
        waited a whole interval, a server restarted daily would never do its daily work."""

        async def run() -> None:
            log.info("schedule.run", name=name)
            try:
                await work()
            except Exception as exc:  # try again next time
                log.error("schedule.failed", name=name, exc_info=exc)

        self._scheduler.add_job(
            run,
            "interval",
            seconds=interval.total_seconds(),
            id=name,
            next_run_time=datetime.now(UTC) + first_after,
        )

    def start(self) -> None:
        """Call from the running event loop."""
        self._scheduler.start()

    def stop(self) -> None:
        """No more runs; also cancels one that is going. Safe to call when not started."""
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
