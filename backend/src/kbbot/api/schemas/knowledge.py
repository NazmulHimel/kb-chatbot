"""Schemas for reviewing learned knowledge."""

from __future__ import annotations

from datetime import datetime
from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from kbbot.application.learning.library import LearnedItem
from kbbot.domain.models import ReviewStatus, SQLExample, VerifiedAnswer


class _ItemOut(BaseModel):
    id: str
    question: str
    status: ReviewStatus
    approvals: int = Field(description="Different users who like the answer")
    edited: bool = Field(description="Changed by an admin: votes no longer change or approve it")
    source_message_id: str | None = Field(description="The answer it was learned from")
    created_at: datetime
    updated_at: datetime


class VerifiedAnswerOut(_ItemOut):
    """A question and its answer, reused for similar questions once approved."""

    answer: str
    outdated: bool = Field(
        description="A passage it is based on has changed or is gone. Not used until an admin "
        "approves it again"
    )

    @classmethod
    def of(cls, item: LearnedItem) -> VerifiedAnswerOut:
        assert isinstance(item, VerifiedAnswer)
        return cls.model_validate(item, from_attributes=True)


class SQLExampleOut(_ItemOut):
    """A question and its query, shown to the SQL model once approved."""

    sql: str

    @classmethod
    def of(cls, item: LearnedItem) -> SQLExampleOut:
        assert isinstance(item, SQLExample)
        return cls.model_validate(item, from_attributes=True)


class VerifiedAnswerList(BaseModel):
    items: list[VerifiedAnswerOut]
    total: int = Field(description="With this status, on all pages")


class SQLExampleList(BaseModel):
    items: list[SQLExampleOut]
    total: int = Field(description="With this status, on all pages")


class ApproveRequest(BaseModel):
    """Optional: without it, whatever text the item has now is approved."""

    model_config = ConfigDict(extra="forbid")

    updated_at: AwareDatetime | None = Field(
        default=None,
        description="As read from the list: 409 if the text has changed since, because a new "
        "vote can bring in a newer answer",
    )


class _EditRequest(BaseModel):
    """Only the given fields change."""

    model_config = ConfigDict(extra="forbid")

    question: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if not self.model_dump(exclude_none=True):
            raise ValueError("give at least one field to change")
        return self


class VerifiedAnswerEdit(_EditRequest):
    answer: str | None = Field(default=None, max_length=10_000)


class SQLExampleEdit(_EditRequest):
    sql: str | None = Field(default=None, max_length=10_000)
