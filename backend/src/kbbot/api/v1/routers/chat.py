"""Ask a question (streamed answer), read conversations and the passages they cite."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from kbbot.api.deps import ContainerDep, PrincipalDep, TenantDep, UserDep, limit_questions
from kbbot.api.schemas.chat import (
    ChatEventOut,
    ChatRequest,
    ConversationList,
    ConversationOut,
    PassageOut,
    read_cursor,
)
from kbbot.api.sse import EventStreamResponse, event_stream
from kbbot.application.chat.conversations import find_conversation
from kbbot.core.errors import NotFound

router = APIRouter(tags=["chat"])


@router.post(
    "/chat",
    status_code=status.HTTP_200_OK,
    response_class=EventStreamResponse,
    dependencies=[Depends(limit_questions)],
    responses={
        200: {
            "model": ChatEventOut,
            "description": "Server-sent events, one per frame",
            # FastAPI would call every non-JSON body a string, which contradicts the model.
            "content": {"text/event-stream": {"schema": {"type": "object"}}},
        }
    },
)
async def chat(
    body: ChatRequest, container: ContainerDep, principal: PrincipalDep
) -> EventStreamResponse:
    """Answer a question as server-sent events: `meta`, then `sql` if shop data is used,
    `token` (many), `citations` if sources are cited, and `done`. A failure after `meta` ends
    the stream with `error`; an unknown conversation is a normal 404. Widget visitors get
    answers from the documents only, unless their widget key allows shop data. 429 with
    `Retry-After` for too many questions from one caller or one tenant."""
    events = container.answer_question.execute(
        principal.tenant_id,
        body.question,
        conversation_id=body.conversation_id,
        user_id=principal.user_id,
        shop_data=principal.shop_data,
    )
    # Fetched before the response starts: what is raised up to here still gets its HTTP status.
    first = await anext(events)
    return EventStreamResponse(event_stream(first, events))


@router.get("/conversations", response_model=ConversationList)
async def list_conversations(
    container: ContainerDep,
    tenant_id: TenantDep,
    user_id: UserDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    before: Annotated[
        str | None, Query(max_length=100, description="`next` of the previous list")
    ] = None,
) -> ConversationList:
    """The caller's own conversations, most recently used first."""
    conversations = await container.conversations.list_conversations(
        tenant_id, user_id, limit=limit + 1, before=read_cursor(before) if before else None
    )
    return ConversationList.of(conversations, limit=limit)


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
async def get_conversation(
    conversation_id: str,
    container: ContainerDep,
    tenant_id: TenantDep,
    user_id: UserDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> ConversationOut:
    """The conversation with its last `limit` messages (404 if unknown or another user's)."""
    repository = container.conversations
    conversation = await find_conversation(repository, tenant_id, conversation_id, user_id)
    messages = await repository.list_messages(tenant_id, conversation.id, limit=limit + 1)
    shown = messages[-limit:]
    ratings = await container.feedback.ratings_by(tenant_id, user_id, [m.id for m in shown])
    return ConversationOut.of(conversation, shown, ratings, has_more=len(messages) > limit)


@router.get("/chunks/{chunk_id}", response_model=PassageOut)
async def get_passage(chunk_id: str, container: ContainerDep, tenant_id: TenantDep) -> PassageOut:
    """The whole passage behind a citation (its `chunk_id`). 404 if the document has changed
    there or is gone; the citation's `snippet` shows what the answer was based on."""
    for chunk in await container.documents.get_chunks(tenant_id, [chunk_id]):
        document = await container.documents.get_document(tenant_id, chunk.document_id)
        if document is not None:
            return PassageOut.of(chunk, document)
    raise NotFound(f"Passage {chunk_id!r} not found")
