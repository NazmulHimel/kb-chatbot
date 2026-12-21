"""Add knowledge (upload a file or submit a URL, ingested by a background job) or delete it."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile, status

from kbbot.api.deps import ContainerDep, TenantDep
from kbbot.api.schemas.ingestion import (
    JobOut,
    SourceList,
    SourceOut,
    SubmissionOut,
    UrlSubmission,
)
from kbbot.application.ingestion.submit import Submission

router = APIRouter(prefix="/sources", tags=["sources"])


def _accepted(response: Response, submission: Submission) -> SubmissionOut:
    response.headers["Location"] = f"/api/v1/jobs/{submission.job.id}"
    return SubmissionOut(source=SourceOut.of(submission.source), job=JobOut.of(submission.job))


@router.post("/upload", status_code=status.HTTP_202_ACCEPTED, response_model=SubmissionOut)
async def upload(
    response: Response,
    container: ContainerDep,
    tenant_id: TenantDep,
    file: Annotated[UploadFile, File(description="PDF, DOCX, HTML, Markdown, TXT or CSV")],
    title: Annotated[str | None, Form(max_length=500)] = None,
    force: Annotated[bool, Form()] = False,
) -> SubmissionOut:
    """Upload a file. Uploading the same file name again updates that document.

    Returns 202 with the job to poll (also in the ``Location`` header); 413 if the file is
    larger than ``ingestion.max_upload_mb``, 422 for an unsupported type or an empty file.
    """
    max_bytes = container.settings.ingestion.max_upload_bytes
    data = await file.read(max_bytes + 1)  # one byte more than allowed is enough to refuse it
    submission = await container.submit_upload.execute(
        tenant_id,
        filename=file.filename or "",
        data=data,
        content_type=file.content_type,
        title=title,
        force=force,
    )
    return _accepted(response, submission)


@router.post("/url", status_code=status.HTTP_202_ACCEPTED, response_model=SubmissionOut)
async def submit_url(
    body: UrlSubmission, response: Response, container: ContainerDep, tenant_id: TenantDep
) -> SubmissionOut:
    """Fetch and ingest a public web page (http/https; private network addresses are refused)."""
    submission = await container.submit_url.execute(
        tenant_id, url=body.url, name=body.name, force=body.force
    )
    return _accepted(response, submission)


@router.get("", response_model=SourceList)
async def list_sources(container: ContainerDep, tenant_id: TenantDep) -> SourceList:
    """All sources of the tenant, most recently updated first."""
    sources = await container.documents.list_sources(tenant_id)
    sources.sort(key=lambda s: (s.updated_at, s.id), reverse=True)
    return SourceList(items=[SourceOut.of(s) for s in sources])


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(source_id: str, container: ContainerDep, tenant_id: TenantDep) -> Response:
    """Delete a source with its documents and its uploaded file (404 if unknown).

    A web page is not fetched again. Answers learned from the documents go back to review.
    """
    await container.delete_source.execute(tenant_id, source_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
