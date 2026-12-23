"""Schemas for the admin insights."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from kbbot.application.insights.stats import StatsReport
from kbbot.domain.models import AnswerOutcome, Rating, Route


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


class OutcomesOut(BaseModel):
    """How the answers ended."""

    answered: int
    unknown: int = Field(description='"I don\'t know"')
    refused: int = Field(description="Refused by the guardrails")
    stopped: int = Field(description="Stopped by the reader")
    failed: int = Field(description="Broken off by an error")


class RouteCountOut(BaseModel):
    route: Route
    count: int


class StepTimeOut(BaseModel):
    """`first_token` and `total` are counted from the question, the others are one step."""

    model_config = ConfigDict(from_attributes=True)

    step: str
    count: int = Field(description="Answers that had this step")
    average_ms: float
    p95_ms: float = Field(description="95% of the answers were at least as fast")


class StatsOut(BaseModel):
    """The chat of one tenant since `since`."""

    since: datetime
    questions: int = Field(
        description="Can be more than the answers: one that failed before its first word is "
        "not stored"
    )
    conversations: int = Field(description="In which these questions were asked")
    outcomes: OutcomesOut
    thumbs_up: int = Field(description="Votes given since then, also on older answers")
    thumbs_down: int
    routes: list[RouteCountOut] = Field(description="Every route; refused questions have none")
    steps: list[StepTimeOut] = Field(
        description="Only complete answers: neither refused nor broken off"
    )
    prompt_tokens: int
    completion_tokens: int
    llm_calls: int

    @classmethod
    def of(cls, report: StatsReport) -> StatsOut:
        stats = report.stats
        return cls(
            since=report.since,
            questions=stats.questions,
            conversations=stats.conversations,
            outcomes=OutcomesOut(**{o.value: stats.outcomes.get(o, 0) for o in AnswerOutcome}),
            thumbs_up=stats.votes.get(Rating.UP, 0),
            thumbs_down=stats.votes.get(Rating.DOWN, 0),
            routes=[RouteCountOut(route=r, count=stats.routes.get(r, 0)) for r in Route],
            steps=[StepTimeOut.model_validate(s) for s in stats.steps],
            prompt_tokens=stats.prompt_tokens,
            completion_tokens=stats.completion_tokens,
            llm_calls=stats.llm_calls,
        )
