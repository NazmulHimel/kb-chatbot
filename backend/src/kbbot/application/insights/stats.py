"""Use case: how the chat did in the last days (votes, route mix, time per step)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from kbbot.domain.models import ChatStats
from kbbot.domain.ports import ClockPort, InsightsRepository

# As the pipeline runs them; ``first_token`` and ``total`` count from the question.
STEP_ORDER = ("rewrite", "route", "retrieve", "sql", "answer", "first_token", "total")


@dataclass(frozen=True, slots=True, kw_only=True)
class StatsReport:
    since: datetime
    stats: ChatStats


class ReportStats:
    """Statistics of a tenant."""

    def __init__(self, *, insights: InsightsRepository, clock: ClockPort) -> None:
        self._insights = insights
        self._clock = clock

    async def execute(self, tenant_id: str, *, days: int) -> StatsReport:
        """The last ``days`` times 24 hours. Steps in pipeline order, unknown ones last."""
        since = self._clock.now() - timedelta(days=days)
        stats = await self._insights.chat_stats(tenant_id, since)
        rank = {step: i for i, step in enumerate(STEP_ORDER)}
        steps = sorted(stats.steps, key=lambda s: (rank.get(s.step, len(rank)), s.step))
        return StatsReport(since=since, stats=replace(stats, steps=tuple(steps)))
