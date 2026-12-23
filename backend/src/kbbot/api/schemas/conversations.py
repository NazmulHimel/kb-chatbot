"""Schemas for the admin view of conversations.

What a customer wrote (questions, titles, comments, and the query made from a question) is
shown with e-mail addresses, phone and card numbers masked, as in the logs and the gap report.
Answers and passages are shown as they are: the shop's own contact details belong there.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from kbbot.api.schemas.chat import ConversationSummary, MessageOut, write_cursor
from kbbot.application.insights.inspect_conversation import (
    InspectedConversation,
    InspectedMessage,
)
from kbbot.core.pii import mask_pii
from kbbot.domain.models import (
    AnswerOutcome,
    ConversationOverview,
    KnowledgeKind,
    Rating,
    Role,
    Route,
)


def _masked(text: str | None) -> str | None:
    return None if text is None else mask_pii(text)


class AdminConversationSummary(ConversationSummary):
    """A conversation in the list; the counts are over the whole conversation."""

    user_id: str | None = Field(description="Starts with `visitor:` for widget visitors")
    questions: int
    unknown: int = Field(description='Answered with "I don\'t know"')
    thumbs_up: int
    thumbs_down: int


class AdminConversationList(BaseModel):
    """Conversations of all users, most recently used first."""

    items: list[AdminConversationSummary]
    next: str | None = Field(description="Send it as `before` for more; null at the end")

    @classmethod
    def of(cls, found: Sequence[ConversationOverview], *, limit: int) -> AdminConversationList:
        """``found`` holds one more than ``limit`` if there are more."""
        shown = found[:limit]
        return cls(
            items=[
                AdminConversationSummary(
                    id=o.conversation.id,
                    title=_masked(o.conversation.title),
                    created_at=o.conversation.created_at,
                    updated_at=o.conversation.updated_at,
                    user_id=o.conversation.user_id,
                    questions=o.questions,
                    unknown=o.unknown,
                    thumbs_up=o.up,
                    thumbs_down=o.down,
                )
                for o in shown
            ],
            next=write_cursor(shown[-1].conversation) if len(found) > limit else None,
        )


class UsedPassageOut(BaseModel):
    """A passage or reviewed answer the model was given, as it is stored now."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    index: int = Field(description="Its number in the answer, `[index]`")
    cited: bool
    kind: KnowledgeKind | None = Field(description="Null if it has changed or is gone")
    title: str | None
    uri: str | None
    text: str | None = Field(description="Null if it has changed or is gone")


class VoteOut(BaseModel):
    rating: Rating
    comment: str | None
    created_at: datetime


class UsageOut(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    llm_calls: int = 0


class AdminMessageOut(MessageOut):
    """A stored message with everything recorded about it. ``rating`` is not filled here: see
    ``votes``."""

    outcome: AnswerOutcome | None = Field(description="Null for a question")
    blocked: str | None = Field(description="Why the guardrails refused the question")
    standalone_question: str | None = Field(description="The question after rewriting")
    route_reason: str | None
    route_wanted: Route | None = Field(
        description="What the router chose, if the caller may not use shop data"
    )
    sql_error: str | None = Field(description="Error code if the shop data gave no answer")
    model: str | None
    timings_ms: dict[str, float]
    usage: UsageOut | None
    passages: list[UsedPassageOut]
    votes: list[VoteOut]

    @classmethod
    def inspected(cls, item: InspectedMessage) -> AdminMessageOut:
        message, meta = item.message, item.message.metadata
        fields = MessageOut.of(message).model_dump()
        if message.role is Role.USER:
            fields["content"] = mask_pii(message.content)
        fields["sql"] = _masked(fields["sql"])
        return cls(
            **fields,
            outcome=message.outcome,
            blocked=meta.get("blocked"),
            standalone_question=_masked(meta.get("standalone_question")),
            route_reason=meta.get("route_reason"),
            route_wanted=meta.get("route_wanted"),
            sql_error=meta.get("sql_error"),
            model=meta.get("model"),
            timings_ms=meta.get("timings_ms") or {},
            usage=meta.get("usage"),
            passages=[UsedPassageOut.model_validate(p) for p in item.passages],
            votes=[
                VoteOut(rating=v.rating, comment=_masked(v.comment), created_at=v.created_at)
                for v in item.votes
            ],
        )


class AdminConversationOut(ConversationSummary):
    """A conversation and its most recent messages, oldest first."""

    user_id: str | None = Field(description="Starts with `visitor:` for widget visitors")
    messages: list[AdminMessageOut]
    has_more: bool = Field(description="There are older messages than these")

    @classmethod
    def of(cls, inspected: InspectedConversation) -> AdminConversationOut:
        conversation = inspected.conversation
        return cls(
            id=conversation.id,
            title=_masked(conversation.title),
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
            user_id=conversation.user_id,
            messages=[AdminMessageOut.inspected(m) for m in inspected.messages],
            has_more=inspected.has_more,
        )
