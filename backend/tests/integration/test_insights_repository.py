"""Search and statistics for admins, on a real SQLite file."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kbbot.domain.models import (
    STOPPED,
    AnswerOutcome,
    ChatStats,
    Conversation,
    ConversationFilter,
    Feedback,
    Message,
    Rating,
    Role,
    Route,
    freeze,
)
from kbbot.infrastructure.db.insights import SqlInsightsRepository
from kbbot.infrastructure.db.repositories import (
    SqlConversationRepository,
    SqlFeedbackRepository,
)

Sessions = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
ENDINGS: dict[AnswerOutcome, dict[str, Any]] = {
    AnswerOutcome.ANSWERED: {"answered": True},
    AnswerOutcome.UNKNOWN: {"answered": False},
    AnswerOutcome.REFUSED: {"answered": False, "blocked": "injection"},
    AnswerOutcome.STOPPED: {"answered": False, "error": STOPPED},
    AnswerOutcome.FAILED: {"answered": False, "error": "llm-unavailable"},
}


class Chats:
    """Writes conversations; each new one was used one minute after the one before."""

    def __init__(self, sessions: Sessions) -> None:
        self.sessions = sessions
        self.conversations = SqlConversationRepository(sessions)
        self.feedback = SqlFeedbackRepository(sessions)
        self.insights = SqlInsightsRepository(sessions)
        self.count = 0

    async def start(self, id_: str, *, tenant: str = "t1", user: str | None = "u1") -> str:
        self.count += 1
        used_at = NOW + timedelta(minutes=self.count)
        await self.conversations.save_conversation(
            Conversation(id=id_, tenant_id=tenant, user_id=user, updated_at=used_at)
        )
        return id_

    async def turn(
        self,
        conversation: str,
        *,
        question: str = "a question",
        answer: str = "an answer",
        outcome: AnswerOutcome = AnswerOutcome.ANSWERED,
        at: datetime = NOW,
        tenant: str = "t1",
        votes: tuple[Rating, ...] = (),
        voted_at: datetime | None = None,
        **metadata: Any,
    ) -> None:
        common: dict[str, Any] = {"tenant_id": tenant, "conversation_id": conversation}
        await self.conversations.add_message(
            Message(role=Role.USER, content=question, created_at=at, **common)
        )
        message = Message(
            role=Role.ASSISTANT,
            content=answer,
            created_at=at,
            metadata=freeze(ENDINGS[outcome] | metadata),
            **common,
        )
        assert message.outcome is outcome
        await self.conversations.add_message(message)
        for i, rating in enumerate(votes):
            await self.feedback.save(
                Feedback(
                    tenant_id=tenant,
                    message_id=message.id,
                    rating=rating,
                    user_id=f"voter{i}",
                    created_at=voted_at or at,
                )
            )

    async def find(self, tenant: str = "t1", limit: int = 50, **wanted: Any) -> list[str]:
        found = await self.insights.search_conversations(
            tenant, ConversationFilter(**wanted), limit=limit
        )
        return [o.conversation.id for o in found]


@pytest.fixture
def chats(sessions: Sessions) -> Chats:
    return Chats(sessions)


async def test_every_users_conversations_with_their_counts(chats: Chats) -> None:
    for id_, user in (("a", "u1"), ("b", None), ("c", "visitor:x")):
        await chats.turn(await chats.start(id_, user=user))
    await chats.turn("a", outcome=AnswerOutcome.UNKNOWN, votes=(Rating.DOWN, Rating.DOWN))
    await chats.turn("a", outcome=AnswerOutcome.REFUSED, votes=(Rating.UP,))
    await chats.start("empty")
    await chats.turn(await chats.start("other", tenant="t2"), tenant="t2")

    found = await chats.insights.search_conversations("t1", ConversationFilter(), limit=50)
    assert [
        (o.conversation.id, o.conversation.user_id, o.questions, o.unknown, o.up, o.down)
        for o in found
    ] == [
        ("empty", "u1", 0, 0, 0, 0),
        ("c", "visitor:x", 1, 0, 0, 0),
        ("b", None, 1, 0, 0, 0),
        ("a", "u1", 3, 1, 1, 2),
    ]
    assert await chats.find("t2") == ["other"]
    assert await chats.find("t3") == []


async def test_the_list_continues_where_it_ended(chats: Chats) -> None:
    used_at = NOW + timedelta(days=1)
    for id_ in "abcde":  # all used at the same moment
        await chats.conversations.save_conversation(
            Conversation(id=id_, tenant_id="t1", updated_at=used_at)
        )
    await chats.start("older")
    seen, before = [], None
    while page := await chats.insights.search_conversations(
        "t1", ConversationFilter(), limit=2, before=before
    ):
        assert len(page) <= 2
        seen += [o.conversation.id for o in page]
        before = (page[-1].conversation.updated_at, page[-1].conversation.id)
    assert seen == ["e", "d", "c", "b", "a", "older"]


async def test_text_in_questions_and_answers(chats: Chats) -> None:
    await chats.turn(await chats.start("q"), question="Where is my ORDER?")
    await chats.turn(await chats.start("a"), answer="Your order has 50% off_now")
    await chats.turn(await chats.start("x", tenant="t2"), tenant="t2", question="order")
    assert await chats.find(text="order") == ["a", "q"]
    assert await chats.find(text="my order") == ["q"]
    assert await chats.find(text="50%") == ["a"]
    for wildcard in ("5%f", "off now", "off_n_w", "or/der"):
        assert await chats.find(text=wildcard) == [], wildcard
    assert await chats.find(text="f_n") == ["a"]


@pytest.mark.parametrize("letter", ["\u09dc", "\u09dd", "\u09df"])
async def test_bangla_letters_with_a_dot_in_both_spellings(chats: Chats, letter: str) -> None:
    two = {"\u09dc": "\u09a1\u09bc", "\u09dd": "\u09a2\u09bc", "\u09df": "\u09af\u09bc"}[letter]
    await chats.turn(await chats.start("one"), question=f"আমি {letter} চাই")
    await chats.turn(await chats.start("two"), question=f"আমি {two} চাই")
    assert await chats.find(text=f"আমি {letter}") == ["two", "one"]
    assert await chats.find(text=f"আমি {two}") == ["two", "one"]


async def test_filters_have_to_fit_one_answer(chats: Chats) -> None:
    await chats.start("mixed")
    await chats.turn("mixed", route="rag", outcome=AnswerOutcome.UNKNOWN)
    await chats.turn("mixed", route="sql", votes=(Rating.UP,))
    await chats.turn(await chats.start("rag"), route="rag", votes=(Rating.DOWN, Rating.UP))

    assert await chats.find(route=Route.RAG) == ["rag", "mixed"]
    assert await chats.find(route=Route.SQL) == ["mixed"]
    assert await chats.find(route=Route.HYBRID) == []
    assert await chats.find(rating=Rating.UP) == ["rag", "mixed"]
    assert await chats.find(rating=Rating.DOWN) == ["rag"]
    assert await chats.find(route=Route.RAG, rating=Rating.UP) == ["rag"]
    assert await chats.find(route=Route.RAG, outcome=AnswerOutcome.UNKNOWN) == ["mixed"]
    assert await chats.find(route=Route.SQL, outcome=AnswerOutcome.UNKNOWN) == []
    # The text may be in another message than the answer.
    await chats.turn("mixed", question="gift")
    assert await chats.find(route=Route.SQL, text="gift") == ["mixed"]
    assert await chats.find(route=Route.HYBRID, text="gift") == []


async def test_outcomes_mean_the_same_in_sql(chats: Chats) -> None:
    for outcome in AnswerOutcome:
        await chats.turn(await chats.start(outcome.value), outcome=outcome)
    for outcome in AnswerOutcome:
        assert await chats.find(outcome=outcome) == [outcome.value]


async def test_a_period(chats: Chats) -> None:
    await chats.start("c")
    await chats.turn("c", question="early", route="rag", at=NOW)
    await chats.turn("c", question="late", route="sql", at=NOW + timedelta(days=2))
    noon = NOW + timedelta(days=1)
    assert await chats.find(since=NOW) == ["c"]
    assert await chats.find(until=NOW) == []  # not included
    assert await chats.find(since=NOW, until=NOW + timedelta(hours=1)) == ["c"]  # included
    assert await chats.find(since=NOW + timedelta(days=3)) == []
    # Used before and after, but not in between.
    assert await chats.find(since=NOW + timedelta(hours=1), until=noon) == []
    assert await chats.find(since=noon, route=Route.SQL) == ["c"]
    assert await chats.find(since=noon, route=Route.RAG) == []
    assert await chats.find(until=noon, text="early") == ["c"]
    assert await chats.find(until=noon, text="late") == []


async def test_statistics(chats: Chats) -> None:
    await chats.start("a")
    usage = {"prompt_tokens": 100, "completion_tokens": 10, "llm_calls": 3}
    for outcome in AnswerOutcome:
        route = {} if outcome is AnswerOutcome.REFUSED else {"route": "rag"}
        times = {"timings_ms": {"total": 1000.0 if outcome.value == "answered" else 2000.0}}
        await chats.turn("a", outcome=outcome, usage=usage, **route, **times)
    await chats.turn(await chats.start("b"), route="sql", votes=(Rating.UP, Rating.UP, Rating.DOWN))
    # A question that failed before the first word: no answer is stored.
    await chats.conversations.add_message(
        Message(tenant_id="t1", conversation_id="b", role=Role.USER, content="?", created_at=NOW)
    )
    old = NOW - timedelta(days=1)
    await chats.turn("a", route="hybrid", usage=usage, at=old, votes=(Rating.DOWN,))
    await chats.turn("a", at=old, votes=(Rating.UP,), voted_at=NOW)  # an old answer, a new vote
    await chats.turn(await chats.start("x", tenant="t2"), tenant="t2", votes=(Rating.UP,))

    stats = await chats.insights.chat_stats("t1", NOW)
    assert (stats.questions, stats.conversations) == (7, 2)
    assert stats.outcomes == {o: 2 if o is AnswerOutcome.ANSWERED else 1 for o in AnswerOutcome}
    assert stats.routes == {Route.RAG: 4, Route.SQL: 1}
    assert stats.votes == {Rating.UP: 3, Rating.DOWN: 1}
    assert (stats.prompt_tokens, stats.completion_tokens, stats.llm_calls) == (500, 50, 15)
    [total] = stats.steps  # one answered and one unknown; the others are not complete
    assert (total.step, total.count, total.average_ms) == ("total", 2, 1500.0)
    assert await chats.insights.chat_stats("t3", NOW) == ChatStats()


@pytest.mark.parametrize(
    ("count", "p95"), [(1, 1), (2, 2), (19, 19), (20, 19), (21, 20), (40, 38), (100, 95)]
)
async def test_the_95th_percentile_is_the_nearest_rank(chats: Chats, count: int, p95: int) -> None:
    await chats.start("a")
    for i in range(count, 0, -1):
        steps = {"answer": float(i)} | ({"sql": 7} if i == 1 else {})  # a whole number too
        await chats.turn("a", timings_ms=steps)
    steps = {s.step: s for s in (await chats.insights.chat_stats("t1", NOW)).steps}
    answer = steps["answer"]
    assert (answer.count, answer.average_ms, answer.p95_ms) == (count, (count + 1) / 2, p95)
    assert (steps["sql"].count, steps["sql"].p95_ms) == (1, 7)


async def test_one_conversation_is_not_read_through_the_whole_tenant(chats: Chats) -> None:
    """The index by time must not win: every chat question reads its conversation's history."""
    engine = chats.sessions.kw["bind"]
    seen: list[tuple[str, Any]] = []
    event.listen(
        engine.sync_engine,
        "before_cursor_execute",
        lambda _c, _cur, statement, parameters, _ctx, _many: seen.append((statement, parameters)),
    )
    await chats.conversations.list_messages("t1", "c", limit=12)
    await chats.find(text="x", since=NOW)
    await chats.insights.chat_stats("t1", NOW)
    queries = [q for q in seen if "FROM messages" in q[0]]
    plans = []
    async with engine.connect() as connection:
        for statement, parameters in queries:
            rows = await connection.exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", parameters)
            plans.append(" ".join(r[3] for r in rows))
        assert await connection.scalar(text("SELECT count(*) FROM messages")) == 0
    history, search, *stats = plans
    assert "(tenant_id=? AND conversation_id=?)" in history
    assert "(tenant_id=? AND conversation_id=? AND created_at>?)" in search
    assert len(stats) == 3
    assert all("(tenant_id=? AND created_at>?)" in plan for plan in stats)


async def test_the_votes_on_some_messages(chats: Chats) -> None:
    await chats.turn(await chats.start("a"), votes=(Rating.UP, Rating.DOWN))
    await chats.turn("a", votes=(Rating.UP,))
    await chats.turn(await chats.start("x", tenant="t2"), tenant="t2", votes=(Rating.UP,))
    [_, first, _, second] = await chats.conversations.list_messages("t1", "a")
    [theirs] = [m for m in await chats.conversations.list_messages("t2", "x") if m.outcome]

    async def votes(*ids: str) -> list[tuple[str, Rating]]:
        found = await chats.feedback.list_for_messages("t1", ids)
        return [(f.message_id, f.rating) for f in found]

    assert await votes(second.id, theirs.id) == [(second.id, Rating.UP)]
    assert len(await votes(first.id)) == 2
    assert len(await votes(first.id, second.id)) == 3
    assert await votes() == []
