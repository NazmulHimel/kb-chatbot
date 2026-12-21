"""Feedback and the knowledge learned from it."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from kbbot.domain.ids import new_id
from kbbot.domain.models.common import ReviewStatus, require, utcnow


class Rating(StrEnum):
    """Thumbs up or down."""

    UP = "up"
    DOWN = "down"


@dataclass(frozen=True, slots=True, kw_only=True)
class Feedback:
    """A user's rating of an assistant message.

    ``knowledge_id`` is the learned item (:class:`VerifiedAnswer` or :class:`SQLExample`) the
    vote counts for. The item may not exist yet; None if the answer teaches nothing.
    """

    tenant_id: str
    message_id: str
    rating: Rating
    comment: str | None = None
    user_id: str | None = None
    knowledge_id: str | None = None
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedAnswer:
    """A question/answer pair confirmed by users or an admin, reused by retrieval.

    ``outdated``: a passage it is based on has changed or is gone, so an admin should check it.
    Only a pending answer is outdated; approving it confirms the text.
    """

    tenant_id: str
    question: str
    answer: str
    status: ReviewStatus = ReviewStatus.PENDING
    source_message_id: str | None = None
    approvals: int = 0
    edited: bool = False  # by an admin: votes no longer change or approve it
    outdated: bool = False
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        require(bool(self.question.strip()), "Verified answer needs a question")
        require(bool(self.answer.strip()), "Verified answer needs an answer")


@dataclass(frozen=True, slots=True, kw_only=True)
class SQLExample:
    """A question/SQL pair used as a few-shot example for Text-to-SQL."""

    tenant_id: str
    question: str
    sql: str
    status: ReviewStatus = ReviewStatus.PENDING
    source_message_id: str | None = None
    approvals: int = 0
    edited: bool = False  # by an admin: votes no longer change or approve it
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        require(bool(self.question.strip()), "SQL example needs a question")
        require(bool(self.sql.strip()), "SQL example needs SQL")
