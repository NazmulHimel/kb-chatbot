"""Admin: what the bot does not know yet, and how the chat is doing."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from kbbot.api.deps import ContainerDep, TenantDep
from kbbot.api.schemas.insights import GapReportOut, StatsOut

router = APIRouter(prefix="/admin", tags=["admin: insights"])


@router.get("/gap-report", response_model=GapReportOut)
async def gap_report(
    container: ContainerDep,
    tenant_id: TenantDep,
    days: Annotated[
        int | None, Query(ge=1, le=90, description="Default: `learning.gap_window_days`")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100, description="Number of topics")] = 10,
) -> GapReportOut:
    """Questions answered with "I don't know" or rated thumbs-down, grouped by topic.

    The first call can take a while (about 0.1 s per different question on a CPU).
    """
    return GapReportOut.model_validate(
        await container.report_gaps.execute(tenant_id, days=days, limit=limit)
    )


@router.get("/stats", response_model=StatsOut)
async def stats(
    container: ContainerDep,
    tenant_id: TenantDep,
    days: Annotated[int, Query(ge=1, le=90, description="The last n x 24 hours")] = 7,
) -> StatsOut:
    """Questions, how their answers ended, votes, route mix, time per step and tokens."""
    return StatsOut.of(await container.report_stats.execute(tenant_id, days=days))
