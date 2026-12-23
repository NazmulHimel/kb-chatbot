"""The admin use cases over fakes."""

from datetime import timedelta

import pytest

from kbbot.api.schemas.conversations import AdminMessageOut
from kbbot.application.insights.inspect_conversation import InspectConversation, InspectedMessage
from kbbot.application.insights.stats import ReportStats
from kbbot.core.errors import NotFound
from kbbot.domain.models import (
    AnswerOutcome,
    ChatStats,
    Chunk,
    Citation,
    Conversation,
    Document,
    Feedback,
    KnowledgeKind,
    Message,
    Rating,
    Role,
    StepTime,
    VerifiedAnswer,
    freeze,
)
from tests.fakes import (
    FixedClock,
    InMemoryConversationRepository,
    InMemoryDocumentRepository,
    InMemoryFeedbackRepository,
    InMemoryKnowledgeRepository,
)


class World:
    def __init__(self) -> None:
        self.conversations = InMemoryConversationRepository()
        self.documents = InMemoryDocumentRepository()
        self.knowledge = InMemoryKnowledgeRepository()
        self.feedback = InMemoryFeedbackRepository()
        self.inspect = InspectConversation(
            conversations=self.conversations,
            documents=self.documents,
            knowledge=self.knowledge,
            feedback=self.feedback,
        )


async def test_the_sources_an_answer_was_made_from() -> None:
    world = World()
    document = Document(
        tenant_id="t1", source_id="s", title="Returns", uri="https://x/r", content_hash="h"
    )
    chunk = Chunk(id="k1", tenant_id="t1", document_id=document.id, text="7 days", position=0)
    await world.documents.save_document_with_chunks(document, [chunk])
    learned = VerifiedAnswer(id="v1", tenant_id="t1", question="How long?", answer="7 days.")
    await world.knowledge.save_verified_answer(learned)
    conversation = Conversation(tenant_id="t1", user_id="someone")
    await world.conversations.save_conversation(conversation)
    answer = Message(
        tenant_id="t1",
        conversation_id=conversation.id,
        role=Role.ASSISTANT,
        content="7 days [1][3]",
        citations=(
            Citation(index=1, title="Returns", chunk_id="k1"),
            Citation(index=3, title="Old page", uri="https://x/old", chunk_id="gone1"),
        ),
        metadata=freeze({"chunk_ids": ["k1", "v1", "gone1", "gone2"]}),
    )
    await world.conversations.add_message(answer)
    vote = Feedback(tenant_id="t1", message_id=answer.id, rating=Rating.UP)
    await world.feedback.save(vote)

    inspected = await world.inspect.execute("t1", conversation.id, limit=10)
    [message] = inspected.messages
    assert message.votes == (vote,)
    assert [(p.index, p.id, p.cited, p.kind, p.title, p.uri, p.text) for p in message.passages] == [
        (1, "k1", True, KnowledgeKind.CHUNK, "Returns", "https://x/r", "7 days"),
        (2, "v1", False, KnowledgeKind.VERIFIED_ANSWER, "How long?", None, "7 days."),
        (3, "gone1", True, None, "Old page", "https://x/old", None),
        (4, "gone2", False, None, None, None, None),
    ]


async def test_only_the_last_messages_and_only_the_own_tenant() -> None:
    world = World()
    conversation = Conversation(tenant_id="t1")
    await world.conversations.save_conversation(conversation)
    for text in "abc":
        await world.conversations.add_message(
            Message(tenant_id="t1", conversation_id=conversation.id, role=Role.USER, content=text)
        )
    two = await world.inspect.execute("t1", conversation.id, limit=2)
    assert ([m.message.content for m in two.messages], two.has_more) == (["b", "c"], True)
    assert not (await world.inspect.execute("t1", conversation.id, limit=3)).has_more
    for tenant, id_ in (("t2", conversation.id), ("t1", "missing")):
        with pytest.raises(NotFound):
            await world.inspect.execute(tenant, id_, limit=2)


async def test_steps_in_the_order_of_the_pipeline() -> None:
    clock = FixedClock()
    calls = []

    class Insights:
        async def chat_stats(self, tenant_id: str, since: object) -> ChatStats:
            calls.append((tenant_id, since))
            names = ("zeta", "total", "answer", "alpha", "rewrite")
            return ChatStats(
                steps=tuple(StepTime(step=n, count=1, average_ms=1, p95_ms=1) for n in names)
            )

    report = await ReportStats(insights=Insights(), clock=clock).execute(  # type: ignore[arg-type]
        "t1", days=3
    )
    assert [s.step for s in report.stats.steps] == ["rewrite", "answer", "total", "alpha", "zeta"]
    assert calls == [("t1", report.since)]
    assert report.since == clock.now() - timedelta(days=3)


def test_a_question_has_no_outcome() -> None:
    message = Message(tenant_id="t", conversation_id="c", role=Role.USER, content="?")
    assert message.outcome is None
    refused = Message(
        tenant_id="t",
        conversation_id="c",
        role=Role.USER,
        content="?",
        metadata=freeze({"blocked": "injection"}),
    )
    assert refused.outcome is None
    assert {o.value for o in AnswerOutcome} == {
        "answered",
        "unknown",
        "refused",
        "stopped",
        "failed",
    }


def test_a_phone_number_from_the_question_is_masked_in_the_query_too() -> None:
    message = Message(
        tenant_id="t",
        conversation_id="c",
        role=Role.ASSISTANT,
        content="None [1]",
        metadata=freeze({"sql": "SELECT 1 WHERE '01712345678' = city", "route": "sql"}),
    )
    shown = AdminMessageOut.inspected(InspectedMessage(message=message))
    assert shown.sql == "SELECT 1 WHERE '[phone]' = city"
