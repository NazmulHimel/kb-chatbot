"""Admin: describe the shop tables for Text-to-SQL and (re-)index the table cards."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from kbbot.api.deps import ContainerDep, TenantDep
from kbbot.api.schemas.ingestion import JobOut
from kbbot.api.schemas.schema_catalog import (
    SchemaIndexRequest,
    TableAnnotationIn,
    TableCardOut,
    TableList,
    TableSummary,
)
from kbbot.application.sql.schema_catalog import INDEX_SCHEMA

router = APIRouter(prefix="/admin/schema", tags=["admin: schema"])


@router.get("/tables", response_model=TableList)
async def list_tables(container: ContainerDep, tenant_id: TenantDep) -> TableList:
    """Tables the SQL model may query (those with a tenant_id column)."""
    cards = await container.schema_catalog.cards(tenant_id)
    return TableList(
        items=[
            TableSummary(
                name=card.name,
                description=card.description,
                columns=len(card.columns),
                annotated=sum(1 for c in card.columns if c.annotation),
            )
            for card in cards
        ]
    )


@router.get("/tables/{name}", response_model=TableCardOut)
async def get_table(name: str, container: ContainerDep, tenant_id: TenantDep) -> TableCardOut:
    """A table card: columns, notes, admin descriptions, join targets and sample values."""
    return TableCardOut.of(await container.schema_catalog.card(tenant_id, name))


@router.put("/tables/{name}", response_model=TableCardOut)
async def annotate_table(
    name: str, body: TableAnnotationIn, container: ContainerDep, tenant_id: TenantDep
) -> TableCardOut:
    """Replace the table's admin descriptions and re-index its card right away.

    404 for an unknown table, 409 if the descriptions are no longer those of the given
    ``version``, 422 for an unknown column, 503 (nothing saved) when the
    embedding model is unavailable.
    """
    card = await container.annotate_table.execute(
        tenant_id, name, description=body.description, columns=body.columns, seen=body.version
    )
    return TableCardOut.of(card)


@router.post("/index", status_code=status.HTTP_202_ACCEPTED, response_model=JobOut)
async def index_schema(
    response: Response,
    container: ContainerDep,
    tenant_id: TenantDep,
    body: SchemaIndexRequest | None = None,
) -> JobOut:
    """Re-embed the table cards in the background; poll the job (also in ``Location``).

    422 for a table name that is not in the catalog.
    """
    tables = body.tables if body else []
    if tables:
        await container.schema_catalog.check_tables(tables)
    payload = {"tables": tables} if tables else {}
    job = await container.job_queue.enqueue(tenant_id=tenant_id, kind=INDEX_SCHEMA, payload=payload)
    response.headers["Location"] = f"/api/v1/jobs/{job.id}"
    return JobOut.of(job)
