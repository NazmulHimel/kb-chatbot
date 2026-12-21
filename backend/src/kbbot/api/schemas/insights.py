"""Schemas for the admin insights."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class GapTopicOut(BaseModel):
    """Similar questions the bot could not answer well."""

    model_config = ConfigDict(from_attributes=True)

    question: str = Field(description="The wording asked most")
    examples: list[str] = Field(description="Other wordings")
    count: int = Field(description="How often it was asked")
    conversations: int = Field(description="In how many different conversations")
    unanswered: int = Field(description='Answered with "I don\'t know"')
    disliked: int = Field(description="Rated with a thumbs-down")
    last_asked_at: datetime


class GapReportOut(BaseModel):
    """Topics to add knowledge for, those from the most conversations first."""

    model_config = ConfigDict(from_attributes=True)

    since: datetime
    questions: int = Field(description="All badly answered questions since then")
    skipped: int = Field(description="Questions left out because there were too many to compare")
    total_topics: int = Field(description="Before `limit`")
    topics: list[GapTopicOut]
