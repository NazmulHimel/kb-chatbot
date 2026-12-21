"""Use case: which questions the bot could not answer well, grouped into topics.

A question counts as a gap if, in the last ``window_days``, its answer was "I don't know" or got
a thumbs-down that still stands. Refused questions and answers broken off by an error are left
out: new knowledge would not help them.

* **Ranked by conversations, not by questions.** "I don't know" invites the customer to ask in
  another way, so one person can fill a topic alone.
* **Grouping** is greedy, most-asked wording first: a wording joins the topic whose members it
  is most similar to *on average*, if that reaches ``similarity``. The more usual cosine to the
  topic's centre lets big topics swallow unrelated questions.
* **At most ``max_questions`` different wordings** are compared, the most asked and newest,
  because the local model needs about 0.1 s for each on a CPU (once: the embedder remembers
  recent questions). The rest is reported as ``skipped``.
* **Personal data** in a question is masked.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from operator import mul

import structlog

from kbbot.application.learning.lessons import question_key
from kbbot.core.logging import log_step
from kbbot.core.pii import mask_pii
from kbbot.domain.models import Message, Rating, Role
from kbbot.domain.ports import (
    ClockPort,
    ConversationRepository,
    EmbedderPort,
    FeedbackRepository,
)

log = structlog.get_logger(__name__)

MAX_QUESTIONS = 200
EMBED_BATCH = 16
MAX_EXAMPLES = 4


@dataclass(frozen=True, slots=True, kw_only=True)
class GapTopic:
    """Similar questions. An answer that is both unknown and disliked is in both counts, but
    only once in ``count``."""

    question: str  # the wording asked most
    examples: tuple[str, ...]  # other wordings
    count: int
    conversations: int
    unanswered: int
    disliked: int
    last_asked_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class GapReport:
    """``total_topics`` is before ``limit``; ``skipped`` questions are in no topic."""

    since: datetime
    questions: int
    skipped: int
    total_topics: int
    topics: tuple[GapTopic, ...]


@dataclass(slots=True)
class _Asked:
    """One or more wordings with the answers they got, oldest first."""

    wordings: list[str] = field(default_factory=list)
    answers: list[Message] = field(default_factory=list)

    @property
    def rank(self) -> tuple[int, int, datetime]:
        conversations = len({a.conversation_id for a in self.answers})
        return conversations, len(self.answers), max(a.created_at for a in self.answers)


class ReportGaps:
    """Build the knowledge-gap report of a tenant."""

    def __init__(
        self,
        *,
        conversations: ConversationRepository,
        feedback: FeedbackRepository,
        embedder: EmbedderPort,
        clock: ClockPort,
        window_days: int = 7,
        similarity: float = 0.7,
        max_questions: int = MAX_QUESTIONS,
    ) -> None:
        self._conversations = conversations
        self._feedback = feedback
        self._embedder = embedder
        self._clock = clock
        self._window_days = window_days
        self._similarity = similarity
        self._max_questions = max_questions

    async def execute(
        self, tenant_id: str, *, days: int | None = None, limit: int = 10
    ) -> GapReport:
        """The ``limit`` biggest topics of the last ``days`` (default: ``window_days``)."""
        since = self._clock.now() - timedelta(days=days or self._window_days)
        unanswered = await self._conversations.list_unanswered(tenant_id, since)
        votes = await self._feedback.list_since(tenant_id, since, rating=Rating.DOWN)
        disliked = {v.message_id for v in votes}
        rated = await self._conversations.get_messages(tenant_id, sorted(disliked))
        # By id, so an answer that is unknown and disliked counts once.
        asked = _by_wording({m.id: m for m in [*unanswered, *rated]}.values())
        compared, rest = asked[: self._max_questions], asked[self._max_questions :]

        with log_step("gaps.embed", questions=len(compared)):
            texts = [a.wordings[0] for a in compared]
            vectors: list[list[float]] = []
            for i in range(0, len(texts), EMBED_BATCH):  # chat questions get a turn in between
                vectors += await self._embedder.embed_queries(texts[i : i + EMBED_BATCH])
        groups = await asyncio.to_thread(group_similar, vectors, self._similarity)
        merged = [
            _Asked(
                [w for i in group for w in compared[i].wordings],
                [a for i in group for a in compared[i].answers],
            )
            for group in groups
        ]
        merged.sort(key=lambda a: a.rank, reverse=True)
        report = GapReport(
            since=since,
            questions=sum(len(a.answers) for a in asked),
            skipped=sum(len(a.answers) for a in rest),
            total_topics=len(merged),
            topics=tuple(_topic(a, disliked) for a in merged[:limit]),
        )
        log.info(
            "gaps.reported",
            questions=report.questions,
            topics=report.total_topics,
            skipped=report.skipped,
        )
        return report


def _by_wording(answers: Iterable[Message]) -> list[_Asked]:
    """Answers to the same question together (see :func:`question_key`), most asked first."""
    asked: dict[str, _Asked] = {}
    for answer in sorted(answers, key=lambda m: (m.created_at, m.id)):
        meta = answer.metadata
        if answer.role is not Role.ASSISTANT or meta.get("blocked") or meta.get("error"):
            continue
        question = mask_pii(" ".join(str(meta.get("standalone_question") or "").split()))
        if key := question_key(question):
            entry = asked.setdefault(key, _Asked())
            entry.wordings = [question]  # as it was written last
            entry.answers.append(answer)
    return sorted(asked.values(), key=lambda a: a.rank, reverse=True)


def group_similar(vectors: Sequence[Sequence[float]], similarity: float) -> list[list[int]]:
    """Indexes of ``vectors`` (normalised) in groups. The order matters: see the module docs."""
    groups: list[list[int]] = []
    sums: list[list[float]] = []
    for i, vector in enumerate(vectors):
        best, best_similarity = None, similarity
        for g, total in enumerate(sums):
            average = sum(map(mul, total, vector)) / len(groups[g])
            if average >= best_similarity:
                best, best_similarity = g, average
        if best is None:
            groups.append([i])
            sums.append(list(vector))
        else:
            groups[best].append(i)
            sums[best] = [a + b for a, b in zip(sums[best], vector, strict=True)]
    return groups


def _topic(asked: _Asked, disliked: set[str]) -> GapTopic:
    conversations, count, last_asked_at = asked.rank
    return GapTopic(
        question=asked.wordings[0],
        examples=tuple(asked.wordings[1 : 1 + MAX_EXAMPLES]),
        count=count,
        conversations=conversations,
        unanswered=sum(a.metadata.get("answered") is False for a in asked.answers),
        disliked=sum(a.id in disliked for a in asked.answers),
        last_asked_at=last_asked_at,
    )
