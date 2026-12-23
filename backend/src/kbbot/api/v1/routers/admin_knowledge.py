"""Admin: review the verified answers and SQL examples learned from feedback.

Every change takes the ``updated_at`` the admin has read: 409 if the text is another one by now.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from kbbot.api.deps import ContainerDep, TenantDep
from kbbot.api.schemas.knowledge import (
    ReviewRequest,
    SQLExampleEdit,
    SQLExampleList,
    SQLExampleOut,
    VerifiedAnswerEdit,
    VerifiedAnswerList,
    VerifiedAnswerOut,
)
from kbbot.domain.models import KnowledgeKind, ReviewStatus

ANSWER = KnowledgeKind.VERIFIED_ANSWER
EXAMPLE = KnowledgeKind.SQL_EXAMPLE

router = APIRouter(prefix="/admin", tags=["admin: knowledge"])

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]


@router.get("/verified-answers", response_model=VerifiedAnswerList)
async def list_verified_answers(
    container: ContainerDep,
    tenant_id: TenantDep,
    status: ReviewStatus | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
) -> VerifiedAnswerList:
    """Learned answers, most votes first; `status=pending` is the review queue."""
    items = await container.review_knowledge.items(tenant_id, ANSWER, status)
    page = [VerifiedAnswerOut.of(i) for i in items[offset : offset + limit]]
    return VerifiedAnswerList(items=page, total=len(items))


@router.post("/verified-answers/{item_id}/approve", response_model=VerifiedAnswerOut)
async def approve_verified_answer(
    item_id: str,
    container: ContainerDep,
    tenant_id: TenantDep,
    body: ReviewRequest | None = None,
) -> VerifiedAnswerOut:
    """Use the answer for similar questions from now on."""
    seen = body.updated_at if body else None
    return VerifiedAnswerOut.of(
        await container.review_knowledge.approve(tenant_id, ANSWER, item_id, seen=seen)
    )


@router.post("/verified-answers/{item_id}/reject", response_model=VerifiedAnswerOut)
async def reject_verified_answer(
    item_id: str,
    container: ContainerDep,
    tenant_id: TenantDep,
    body: ReviewRequest | None = None,
) -> VerifiedAnswerOut:
    """Never use the answer, whatever users vote. Approving it later is possible."""
    seen = body.updated_at if body else None
    return VerifiedAnswerOut.of(
        await container.review_knowledge.reject(tenant_id, ANSWER, item_id, seen=seen)
    )


@router.patch("/verified-answers/{item_id}", response_model=VerifiedAnswerOut)
async def edit_verified_answer(
    item_id: str, body: VerifiedAnswerEdit, container: ContainerDep, tenant_id: TenantDep
) -> VerifiedAnswerOut:
    """Change the question or answer; the status stays. An approved answer is used in its new
    form right away."""
    item = await container.review_knowledge.edit(
        tenant_id,
        ANSWER,
        item_id,
        question=body.question,
        text=body.answer,
        seen=body.updated_at,
    )
    return VerifiedAnswerOut.of(item)


@router.get("/sql-examples", response_model=SQLExampleList)
async def list_sql_examples(
    container: ContainerDep,
    tenant_id: TenantDep,
    status: ReviewStatus | None = None,
    limit: Limit = 100,
    offset: Offset = 0,
) -> SQLExampleList:
    """Hand-written and learned SQL examples, most votes first."""
    items = await container.review_knowledge.items(tenant_id, EXAMPLE, status)
    page = [SQLExampleOut.of(i) for i in items[offset : offset + limit]]
    return SQLExampleList(items=page, total=len(items))


@router.post("/sql-examples/{item_id}/approve", response_model=SQLExampleOut)
async def approve_sql_example(
    item_id: str,
    container: ContainerDep,
    tenant_id: TenantDep,
    body: ReviewRequest | None = None,
) -> SQLExampleOut:
    """Show the query to the SQL model from now on. It is test-run first: 400 if it breaks a
    safety rule, 422 if it does not run."""
    seen = body.updated_at if body else None
    return SQLExampleOut.of(
        await container.review_knowledge.approve(tenant_id, EXAMPLE, item_id, seen=seen)
    )


@router.post("/sql-examples/{item_id}/reject", response_model=SQLExampleOut)
async def reject_sql_example(
    item_id: str,
    container: ContainerDep,
    tenant_id: TenantDep,
    body: ReviewRequest | None = None,
) -> SQLExampleOut:
    """Never show the query to the SQL model. Approving it later is possible."""
    seen = body.updated_at if body else None
    return SQLExampleOut.of(
        await container.review_knowledge.reject(tenant_id, EXAMPLE, item_id, seen=seen)
    )


@router.patch("/sql-examples/{item_id}", response_model=SQLExampleOut)
async def edit_sql_example(
    item_id: str, body: SQLExampleEdit, container: ContainerDep, tenant_id: TenantDep
) -> SQLExampleOut:
    """Change the question or the query; the status stays. A new query is test-run first."""
    item = await container.review_knowledge.edit(
        tenant_id,
        EXAMPLE,
        item_id,
        question=body.question,
        text=body.sql,
        seen=body.updated_at,
    )
    return SQLExampleOut.of(item)
