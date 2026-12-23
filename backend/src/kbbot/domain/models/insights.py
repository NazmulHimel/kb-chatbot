"""What the admin panel shows about past conversations. Read-only."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from kbbot.domain.models.conversation import AnswerOutcome, Conversation
from kbbot.domain.models.learning import Rating
from kbbot.domain.models.routing import Route


@dataclass(frozen=True, slots=True, kw_only=True)
class ConversationFilter:
    """Which conversations to list; what is None does not matter.

    ``route``, ``outcome`` and ``rating`` must all fit **one** answer. ``text`` may be in any
    message. With a period, that answer and that message must be from it (``until`` excluded).
    """

    text: str | None = None
    route: Route | None = None
    outcome: AnswerOutcome | None = None
    rating: Rating | None = None
    since: datetime | None = None
    until: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ConversationOverview:
    """A conversation with counts over all its messages."""

    conversation: Conversation
    questions: int = 0
    unknown: int = 0  # answered with "I don't know"
    up: int = 0
    down: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class StepTime:
    """How long one step took, over ``count`` answers. ``p95_ms`` is a measured value: 95% of
    the answers were at least as fast (nearest rank)."""

    step: str
    count: int
    average_ms: float
    p95_ms: float


@dataclass(frozen=True, slots=True, kw_only=True)
class ChatStats:
    """Counts of one tenant over a period."""

    questions: int = 0
    conversations: int = 0
    outcomes: Mapping[AnswerOutcome, int] = field(default_factory=dict)
    routes: Mapping[Route, int] = field(default_factory=dict)
    votes: Mapping[Rating, int] = field(default_factory=dict)
    steps: tuple[StepTime, ...] = ()
    prompt_tokens: int = 0
    completion_tokens: int = 0
    llm_calls: int = 0
