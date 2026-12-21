from __future__ import annotations

import math
import random
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from kbbot.application.learning.gap_report import GapReport, ReportGaps, group_similar
from kbbot.domain.models import Feedback, Message, Rating, Role, freeze
from tests.fakes import (
    FakeEmbedder,
    FixedClock,
    InMemoryConversationRepository,
    InMemoryFeedbackRepository,
)

TENANT = "demo"
NOW = datetime(2026, 12, 21, 12, tzinfo=UTC)
GIFT, WRAP, SHIP, HOURS = (
    "Do you offer gift wrapping?",
    "Can you wrap it as a gift?",
    "Do you ship abroad?",
    "When do you open?",
)


def at(degrees: float) -> list[float]:
    return [math.cos(math.radians(degrees)), math.sin(math.radians(degrees))]


class AngleEmbedder(FakeEmbedder):
    """Every question has a fixed direction, so similarities are known."""

    angles = {GIFT: 0.0, WRAP: 10.0, SHIP: 90.0, HOURS: 180.0}  # noqa: RUF012

    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []

    def vector(self, text: str) -> list[float]:
        self.texts.append(text)
        return at(self.angles.get(text, 270.0))


class World:
    def __init__(self) -> None:
        self.conversations = InMemoryConversationRepository()
        self.feedback = InMemoryFeedbackRepository()
        self.embedder = AngleEmbedder()

    async def ask(
        self,
        question: str,
        conversation: str,
        *,
        answered: bool = False,
        votes: Sequence[Rating] = (),
        hours_ago: float = 1,
        voted_hours_ago: float = 1,
        role: Role = Role.ASSISTANT,
        tenant: str = TENANT,
        **metadata: Any,
    ) -> None:
        meta = {"route": "rag", "answered": answered, "standalone_question": question}
        message = Message(
            tenant_id=tenant,
            conversation_id=conversation,
            role=role,
            content="...",
            metadata=freeze(meta | metadata),
            created_at=NOW - timedelta(hours=hours_ago),
        )
        await self.conversations.add_message(message)
        for i, rating in enumerate(votes):
            await self.feedback.save(
                Feedback(
                    tenant_id=tenant,
                    message_id=message.id,
                    rating=rating,
                    user_id=f"u{i}",
                    created_at=NOW - timedelta(hours=voted_hours_ago),
                )
            )

    async def report(self, days: int | None = None, limit: int = 10, **options: Any) -> GapReport:
        use_case = ReportGaps(
            conversations=self.conversations,
            feedback=self.feedback,
            embedder=self.embedder,
            clock=FixedClock(NOW),
            **options,
        )
        return await use_case.execute(TENANT, days=days, limit=limit)


@pytest.fixture
def world() -> World:
    return World()


async def test_similar_questions_become_one_topic(world: World) -> None:
    await world.ask(WRAP, "c1", hours_ago=5)
    await world.ask(GIFT, "c2", hours_ago=3)
    await world.ask("do you offer  GIFT wrapping", "c3", answered=True, votes=[Rating.DOWN])
    await world.ask(SHIP, "c4", hours_ago=2)
    world.embedder.angles = {**world.embedder.angles, "do you offer GIFT wrapping": 0.0}

    report = await world.report()
    assert (report.since, report.questions, report.skipped) == (NOW - timedelta(days=7), 4, 0)
    gift, ship = report.topics
    assert (gift.question, gift.examples) == ("do you offer GIFT wrapping", (WRAP,))
    assert (gift.count, gift.conversations, gift.unanswered, gift.disliked) == (3, 3, 2, 1)
    assert gift.last_asked_at == NOW - timedelta(hours=1)
    assert (ship.question, ship.examples, ship.count) == (SHIP, (), 1)
    assert len(world.embedder.texts) == 3  # the same question in other spelling is embedded once


async def test_an_unknown_and_disliked_answer_counts_once(world: World) -> None:
    await world.ask(GIFT, "c1", votes=[Rating.DOWN, Rating.DOWN, Rating.UP])
    report = await world.report()
    [topic] = report.topics
    assert report.questions == 1
    assert (topic.count, topic.unanswered, topic.disliked) == (1, 1, 1)


async def test_one_person_asking_again_and_again_does_not_make_a_big_topic(world: World) -> None:
    for _ in range(5):
        await world.ask(GIFT, "c1")
    await world.ask(SHIP, "c2", hours_ago=3)
    await world.ask(SHIP, "c3", hours_ago=2)
    await world.ask(HOURS, "c4")
    topics = (await world.report()).topics
    assert [(t.question, t.conversations, t.count) for t in topics] == [
        (SHIP, 2, 2),
        (GIFT, 1, 5),
        (HOURS, 1, 1),
    ]


async def test_what_is_not_a_gap(world: World) -> None:
    down = [Rating.DOWN]
    await world.ask(GIFT, "c1", answered=True)
    await world.ask(GIFT, "c1", answered=True, votes=[Rating.UP])
    await world.ask(GIFT, "c1", blocked="injection", votes=down)
    await world.ask(GIFT, "c1", error="llm-unavailable", votes=down)
    await world.ask("", "c1", votes=down)
    await world.ask(" ?! ", "c1")
    await world.ask(GIFT, "c1", role=Role.USER, votes=down)
    await world.ask(GIFT, "c1", tenant="acme", votes=down)
    await world.ask(GIFT, "c1", hours_ago=24 * 7 + 1)
    await world.ask(GIFT, "c1", votes=down, hours_ago=200, voted_hours_ago=200)
    report = await world.report()
    assert (report.questions, report.total_topics, report.topics) == (0, 0, ())
    assert world.embedder.texts == []


async def test_a_new_vote_on_an_old_answer_counts(world: World) -> None:
    await world.ask(GIFT, "c1", answered=True, votes=[Rating.DOWN], hours_ago=300)
    [topic] = (await world.report()).topics
    assert topic.disliked == 1
    assert (await world.report(days=1)).questions == 1


async def test_window_and_number_of_topics(world: World) -> None:
    await world.ask(GIFT, "c1", hours_ago=30)
    await world.ask(SHIP, "c2", hours_ago=2)
    assert [t.question for t in (await world.report(days=1)).topics] == [SHIP]
    assert (await world.report(window_days=1)).questions == 1
    report = await world.report(limit=1)
    assert ([t.question for t in report.topics], report.total_topics) == ([SHIP], 2)


async def test_too_many_questions_keep_the_most_asked(world: World) -> None:
    await world.ask(GIFT, "c1", hours_ago=9)
    await world.ask(GIFT, "c2", hours_ago=9)
    await world.ask(SHIP, "c3", hours_ago=5)
    await world.ask(HOURS, "c4", hours_ago=1)
    report = await world.report(max_questions=2)
    assert [t.question for t in report.topics] == [GIFT, HOURS]
    assert (report.questions, report.skipped, report.total_topics) == (4, 1, 2)


async def test_personal_data_is_masked_and_examples_are_few(world: World) -> None:
    await world.ask("Why was 01712345678 called?", "c0")
    for i in range(8):
        await world.ask(f"Why was number {i} called?", f"c{i}", hours_ago=2)
    [topic] = (await world.report()).topics
    assert topic.question == "Why was [phone] called?"
    assert (len(topic.examples), topic.count) == (4, 9)
    assert not any("017" in text for text in world.embedder.texts)


def test_a_big_group_does_not_swallow_its_surroundings() -> None:
    """Questions share a common part, so the centre of many is similar to nearly all others."""

    def question(common: float, own: int) -> list[float]:
        vector = [0.0] * 22
        vector[0], vector[own] = math.sqrt(common), math.sqrt(1 - common)
        return vector

    topic = [question(0.7, i) for i in range(1, 21)]  # 0.70 to each other
    outsider = question(0.65, 21)  # 0.67 to each of them, but 0.80 to their centre
    assert group_similar([*topic, outsider], 0.69) == [list(range(20)), [20]]


def test_groups_join_the_most_similar_one() -> None:
    assert group_similar([at(0), at(60), at(35)], 0.7) == [[0], [1, 2]]
    assert group_similar([at(0), at(0)], 1.0) in ([[0, 1]], [[0], [1]])
    assert group_similar([], 0.7) == []


def test_every_vector_is_in_exactly_one_group() -> None:
    rng = random.Random(1)
    vectors = [at(rng.uniform(0, 360)) for _ in range(60)]
    groups = group_similar(vectors, 0.7)
    assert sorted(i for g in groups for i in g) == list(range(60))
    assert 3 <= len(groups) <= 10
