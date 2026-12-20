"""Follow background ingestion jobs."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from kbbot.api.deps import ContainerDep, TenantDep
from kbbot.api.schemas.ingestion import JobList, JobOut
from kbbot.core.errors import NotFound

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", response_model=JobList)
async def list_jobs(
    container: ContainerDep,
    tenant_id: TenantDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> JobList:
    """The tenant's most recent jobs, newest first."""
    jobs = await container.jobs.list_recent(tenant_id, limit=limit)
    return JobList(items=[JobOut.of(j) for j in jobs])


@router.get("/{job_id}", response_model=JobOut)
async def get_job(job_id: str, container: ContainerDep, tenant_id: TenantDep) -> JobOut:
    """The current state of a job (404 if unknown or another tenant's)."""
    job = await container.job_queue.get(tenant_id, job_id)
    if job is None:
        raise NotFound(f"Job {job_id} not found")
    return JobOut.of(job)
