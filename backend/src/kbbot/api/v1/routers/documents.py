"""List and delete ingested documents."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from kbbot.api.deps import ContainerDep, TenantDep
from kbbot.api.schemas.ingestion import DocumentList, DocumentOut

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("", response_model=DocumentList)
async def list_documents(
    container: ContainerDep,
    tenant_id: TenantDep,
    source_id: Annotated[str | None, Query(max_length=36)] = None,
) -> DocumentList:
    """The tenant's documents with their chunk counts, most recently updated first."""
    documents = await container.documents.list_documents(tenant_id, source_id=source_id)
    counts = await container.documents.chunk_counts(tenant_id)
    documents.sort(key=lambda d: (d.updated_at, d.id), reverse=True)
    return DocumentList(items=[DocumentOut.of(d, counts.get(d.id, 0)) for d in documents])


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: str, container: ContainerDep, tenant_id: TenantDep
) -> Response:
    """Delete a document with its chunks and search index entries (404 if unknown).

    A web page's source is deleted too, so it is not fetched again. Answers learned from the
    document go back to review.
    """
    await container.delete_document.execute(tenant_id, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
