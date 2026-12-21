"""Schemas for the chat: the request, the events of the answer and stored conversations.

The ``*Event`` models are the ``data`` of the server-sent events. ``type`` repeats the event's
name, so clients can treat them as one discriminated union.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from kbbot.application.chat import events
from kbbot.domain.models import Citation, Conversation, Language, Message, Role, Route

# Far above ``chat.max_question_chars``, whose limit gets a friendly answer instead of a 422.
MAX_QUESTION_CHARS = 20_000

Cell = str | int | float | bool | None


class ChatRequest(BaseModel):
    """One message of a user."""

    model_config = ConfigDict(extra="forbid")  # a misspelt conversation_id must not be ignored

    question: str = Field(max_length=MAX_QUESTION_CHARS)
    conversation_id: str | None = Field(
        default=None, max_length=36, description="Omit it to start a new conversation"
    )


class CitationOut(BaseModel):
    """A source the answer refers to as ``[index]``."""

    index: int
    title: str
    uri: str | None
    chunk_id: str | None
    snippet: str | None

    @classmethod
    def of(cls, citation: Citation) -> CitationOut:
        return cls(
            index=citation.index,
            title=citation.title,
            uri=citation.uri,
            chunk_id=citation.chunk_id,
            snippet=citation.snippet,
        )


# --------------------------------------------------------------------------- events


class MetaEvent(BaseModel):
    """Always first."""

    type: Literal["meta"] = "meta"
    conversation_id: str = Field(description="Send it with the next question")
    message_id: str = Field(description="Id of the answer, for feedback")
    language: Language
    route: Route | None = Field(description="null when the question was refused")


class TokenEvent(BaseModel):
    """The next piece of the answer (Markdown)."""

    type: Literal["token"] = "token"
    text: str


class SqlEvent(BaseModel):
    """The shop data behind the answer."""

    type: Literal["sql"] = "sql"
    sql: str
    columns: list[str]
    rows: list[list[Cell]]
    truncated: bool = Field(description="The query found more rows than are sent")


class CitationsEvent(BaseModel):
    """The sources the answer cites."""

    type: Literal["citations"] = "citations"
    items: list[CitationOut]


class DoneEvent(BaseModel):
    """Last event of a complete, saved answer."""

    type: Literal["done"] = "done"
    message_id: str
    answered: bool = Field(description="false for a refusal or 'I don't know'")


class ErrorEvent(BaseModel):
    """Last event when the answer failed; ``message`` can be shown to the user."""

    type: Literal["error"] = "error"
    code: str
    message: str


ChatEventOut = Annotated[
    MetaEvent | TokenEvent | SqlEvent | CitationsEvent | DoneEvent | ErrorEvent,
    Field(discriminator="type"),
]


def event_out(event: events.ChatEvent) -> ChatEventOut:
    """The wire format of a chat event."""
    match event:
        case events.Meta():
            return MetaEvent(
                conversation_id=event.conversation_id,
                message_id=event.message_id,
                language=event.language,
                route=event.route,
            )
        case events.Token():
            return TokenEvent(text=event.text)
        case events.SqlBlock():
            return SqlEvent(
                sql=event.sql,
                columns=list(event.columns),
                rows=[list(row) for row in event.rows],
                truncated=event.truncated,
            )
        case events.Citations():
            return CitationsEvent(items=[CitationOut.of(c) for c in event.items])
        case events.Done():
            return DoneEvent(message_id=event.message_id, answered=event.answered)
        case events.Error():
            return ErrorEvent(code=event.code, message=event.message)


# --------------------------------------------------------------------------- conversations


class MessageOut(BaseModel):
    """A stored message. The fields after ``citations`` are only set on answers."""

    id: str
    role: Role
    content: str
    created_at: datetime
    citations: list[CitationOut]
    route: Route | None = None
    language: Language | None = None
    answered: bool | None = None
    sql: str | None = Field(default=None, description="The query; its rows are not stored")
    row_count: int | None = None
    from_verified: bool | None = Field(
        default=None, description="A reviewed answer was among the sources"
    )
    error: str | None = Field(default=None, description="Error code if the answer broke off")

    @classmethod
    def of(cls, message: Message) -> MessageOut:
        # Picked by name: the rest of the metadata (prompt details, timings) is internal.
        meta = message.metadata
        return cls(
            id=message.id,
            role=message.role,
            content=message.content,
            created_at=message.created_at,
            citations=[CitationOut.of(c) for c in message.citations],
            route=meta.get("route"),
            language=meta.get("language"),
            answered=meta.get("answered"),
            sql=meta.get("sql"),
            row_count=meta.get("row_count"),
            from_verified=meta.get("from_verified"),
            error=meta.get("error"),
        )


class ConversationOut(BaseModel):
    """A conversation and its most recent messages, oldest first."""

    id: str
    title: str | None
    created_at: datetime
    updated_at: datetime
    messages: list[MessageOut]
    has_more: bool = Field(description="There are older messages than these")

    @classmethod
    def of(
        cls, conversation: Conversation, messages: Sequence[Message], *, has_more: bool
    ) -> ConversationOut:
        return cls(
            id=conversation.id,
            title=conversation.title,
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
            messages=[MessageOut.of(m) for m in messages],
            has_more=has_more,
        )
