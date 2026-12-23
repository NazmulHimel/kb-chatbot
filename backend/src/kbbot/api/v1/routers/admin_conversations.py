"""Admin: search the conversations of all users and open one for debugging."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import AwareDatetime

from kbbot.api.deps import ContainerDep, TenantDep
from kbbot.api.schemas.chat import read_cursor
from kbbot.api.schemas.conversations import AdminConversationList, AdminConversationOut
from kbbot.domain.models import AnswerOutcome, ConversationFilter, Rating, Route

router = APIRouter(prefix="/admin/conversations", tags=["admin: conversations"])


@router.get("", response_model=AdminConversationList)
async def search_conversations(
    container: ContainerDep,
    tenant_id: TenantDep,
    q: Annotated[
        str | None, Query(max_length=200, description="Text in a question or an answer")
    ] = None,
    route: Route | None = None,
    outcome: Annotated[AnswerOutcome | None, Query(description="How the answer ended")] = None,
    rating: Rating | None = None,
    since: Annotated[AwareDatetime | None, Query(description="With a time zone")] = None,
    until: Annotated[
        AwareDatetime | None, Query(description="With a time zone; not included")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    before: Annotated[
        str | None, Query(max_length=100, description="`next` of the previous list")
    ] = None,
) -> AdminConversationList:
    """Conversations of all users, most recently used first. `route`, `outcome` and `rating`
    have to fit the same answer; with a period, one from that period."""
    wanted = ConversationFilter(
        text=(q or "").strip() or None,
        route=route,
        outcome=outcome,
        rating=rating,
        since=since,
        until=until,
    )
    found = await container.insights.search_conversations(
        tenant_id, wanted, limit=limit + 1, before=read_cursor(before) if before else None
    )
    return AdminConversationList.of(found, limit=limit)


@router.get("/{conversation_id}", response_model=AdminConversationOut)
async def inspect_conversation(
    conversation_id: str,
    container: ContainerDep,
    tenant_id: TenantDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> AdminConversationOut:
    """Any user's conversation with its last `limit` messages: route, sources, SQL, timings,
    tokens and votes of each answer."""
    return AdminConversationOut.of(
        await container.inspect_conversation.execute(tenant_id, conversation_id, limit=limit)
    )
