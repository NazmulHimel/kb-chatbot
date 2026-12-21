"""Admin: check web pages and the shop schema now instead of waiting for the schedule.

Not protected yet: admin roles arrive with authentication in Prompt 13.
"""

from __future__ import annotations

from fastapi import APIRouter, status

from kbbot.api.deps import ContainerDep, TenantDep
from kbbot.api.schemas.ingestion import JobList, JobOut

router = APIRouter(prefix="/admin", tags=["admin: resync"])


@router.post("/resync", status_code=status.HTTP_202_ACCEPTED, response_model=JobList)
async def resync(container: ContainerDep, tenant_id: TenantDep) -> JobList:
    """Fetch all web pages again (`resync_urls`) and re-index the shop schema (`index_schema`).

    Returns the jobs to poll. A page check that is already waiting or running is returned
    instead of starting another; what does not exist (no pages, no shop database) is left out.
    """
    return JobList(items=[JobOut.of(j) for j in await container.resync.tenant(tenant_id)])
