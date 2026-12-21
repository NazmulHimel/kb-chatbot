from dataclasses import replace
from typing import Any

import pytest

from kbbot.application.chat.text import strip_citations
from kbbot.application.learning.lessons import lesson_from, question_key
from kbbot.application.learning.library import KnowledgeLibrary
from kbbot.application.learning.record_feedback import RecordFeedback
from kbbot.core.errors import NotFound, ServiceUnavailable
from kbbot.domain.models import (
    Chunk,
    Citation,
    Conversation,
    Feedback,
    KnowledgeKind,
    Message,
    Rating,
    ReviewStatus,
    Role,
    SQLExample,
    VerifiedAnswer,
    freeze,
)
from tests.fakes import (
    FakeEmbedder,
    InMemoryConversationRepository,
    InMemoryDocumentRepository,
    InMemoryFeedbackRepository,
    InMemoryKnowledgeRepository,
    InMemoryVectorStore,
)

TENANT = "demo"
UP, DOWN = Rating.UP, Rating.DOWN
CITED = (Citation(index=1, title="Returns"),)
SQL = "SELECT COUNT(*) AS n FROM orders"


def answer(
    content: str = "Within 7 days [1].",
    *,
    question: str = "What is the return window?",
    citations: tuple[Citation, ...] = CITED,
    role: Role = Role.ASSISTANT,
    tenant_id: str = TENANT,
    **metadata: Any,
) -> Message:
    base = {"route": "rag", "answered": True, "standalone_question": question}
    return Message(
        tenant_id=tenant_id,
        conversation_id="c",
        role=role,
        content=content,
        citations=citations,
        metadata=freeze(base | metadata),
    )


class World:
    def __init__(self, threshold: int = 3) -> None:
        self.conversations = InMemoryConversationRepository()
        self.feedback = InMemoryFeedbackRepository()
        self.documents = InMemoryDocumentRepository()
        self.knowledge = InMemoryKnowledgeRepository()
        self.vectors = InMemoryVectorStore()
        self.embedder = FakeEmbedder()
        library = KnowledgeLibrary(
            knowledge=self.knowledge, embedder=self.embedder, vectors=self.vectors
        )
        self.use_case = RecordFeedback(
            conversations=self.conversations,
            feedback=self.feedback,
            documents=self.documents,
            library=library,
            auto_approve_threshold=threshold,
        )

    async def vote(
        self, user: str | None, rating: Rating = UP, message: Message | None = None
    ) -> Feedback:
        """``user`` asks in a conversation of their own and rates the answer."""
        conversation = Conversation(tenant_id=TENANT, user_id=user)
        await self.conversations.save_conversation(conversation)
        message = replace(message or answer(), conversation_id=conversation.id)
        await self.conversations.add_message(message)
        return await self.use_case.execute(TENANT, message.id, rating, user_id=user)

    @property
    def verified(self) -> VerifiedAnswer:
        [item] = self.knowledge.answers.values()
        return item

    @property
    def example(self) -> SQLExample:
        [item] = self.knowledge.examples.values()
        return item

    async def indexed(self, kind: KnowledgeKind = KnowledgeKind.VERIFIED_ANSWER) -> list[str]:
        return await self.vectors.list_ids(TENANT, kind)


@pytest.fixture
def world() -> World:
    return World()


# --------------------------------------------------------------------------- learning


async def test_a_thumbs_up_creates_a_pending_answer_that_is_not_indexed(world: World) -> None:
    feedback = await world.vote("u1")
    item = world.verified
    assert (item.question, item.answer) == ("What is the return window?", "Within 7 days.")
    assert (item.status, item.approvals) == (ReviewStatus.PENDING, 1)
    assert (item.id, item.source_message_id) == (feedback.knowledge_id, feedback.message_id)
    assert await world.indexed() == []


@pytest.mark.parametrize("route", ["sql", "hybrid"])
async def test_answers_with_shop_data_teach_their_query(world: World, route: str) -> None:
    message = answer("191 orders [1].", question="Total orders", route=route, sql=f" {SQL} ")
    await world.vote("u1", message=message)
    assert (world.example.question, world.example.sql) == ("Total orders", SQL)
    assert world.example.status is ReviewStatus.PENDING
    assert world.knowledge.answers == {}  # "191 orders" would be wrong tomorrow


async def test_a_shop_question_answered_from_documents_teaches_the_answer(world: World) -> None:
    await world.vote("u1", message=answer(route="sql", sql_error="sql-not-answerable"))
    assert world.verified.answer == "Within 7 days."


@pytest.mark.parametrize(
    "message",
    [
        answer(route="chitchat"),
        answer(route=None, blocked="injection"),
        answer(answered=False),
        answer(answered=False, error="llm-unavailable"),
        answer(from_verified=True),
        answer(citations=()),
        answer(question=""),
        answer(question="?"),
        answer(question="I am rahim@example.com, can I return it?"),
        answer(question="Orders of 01712345678", route="sql", sql=SQL),
        answer("[1]"),
        answer(role=Role.USER),
    ],
)
def test_what_teaches_nothing(message: Message) -> None:
    assert lesson_from(message) is None


async def test_rating_such_an_answer_only_stores_the_rating(world: World) -> None:
    feedback = await world.vote("u1", message=answer(route="chitchat"))
    assert feedback.knowledge_id is None
    assert world.feedback.items == [feedback]
    assert world.knowledge.answers == {}


def test_question_keys() -> None:
    same = [
        "What is the return window?",
        "  what is THE return  window ",
        "What is the return window…",
    ]
    assert len({question_key(q) for q in same}) == 1
    # Vowel signs at the end are part of the word.
    assert question_key("দাম কী?") == question_key("দাম কী।") != question_key("দাম ক")
    assert question_key("What is ORD-1?") != question_key("What is ORD-2?")


@pytest.mark.parametrize(
    ("text", "plain"),
    [
        ("Within 7 days [1][2].", "Within 7 days."),
        ("Free [1, 2] above ৳2000 [1†source].\n- a [2]", "Free above ৳2000.\n- a"),
        ("In [2026] it is a[b].", "In [2026] it is a[b]."),
    ],
)
def test_citation_marks_are_removed(text: str, plain: str) -> None:
    assert strip_citations(text) == plain


# --------------------------------------------------------------------------- approval


async def test_enough_different_users_approve_and_index_it(world: World) -> None:
    for user in ("u1", "u1", "u1", None, None, "u2"):  # one user once, anonymous never
        await world.vote(user)
    assert (world.verified.status, world.verified.approvals) == (ReviewStatus.PENDING, 2)
    assert await world.indexed() == []

    await world.vote("u3", message=answer("7 days [2].", question="what is the return window"))
    assert (world.verified.status, world.verified.approvals) == (ReviewStatus.APPROVED, 3)
    assert await world.indexed() == [world.verified.id]


async def test_sql_examples_are_approved_per_query(world: World) -> None:
    count = answer(question="Total orders", route="sql", sql=SQL)
    other = answer(question="Total orders", route="sql", sql="SELECT 1")
    await world.vote("u1", message=count)
    await world.vote("u2", message=other)
    await world.vote("u3", message=replace(count, id="m3"))
    assert len(world.knowledge.examples) == 2
    assert await world.indexed(KnowledgeKind.SQL_EXAMPLE) == []

    again = answer(question="total orders?", route="sql", sql=f"{SQL.replace(' ', chr(10))};")
    await world.vote("u4", message=again)
    [approved] = await world.knowledge.list_sql_examples(TENANT, status=ReviewStatus.APPROVED)
    assert approved.approvals == 3
    assert await world.indexed(KnowledgeKind.SQL_EXAMPLE) == [approved.id]


async def test_votes_against_count(world: World) -> None:
    await world.vote("u9", DOWN)
    assert world.knowledge.answers == {}  # a thumbs-down alone teaches nothing
    for user in ("u1", "u2", "u3"):
        await world.vote(user)
    assert (world.verified.status, world.verified.approvals) == (ReviewStatus.PENDING, 3)
    await world.vote("u4")  # 4 for, 1 against
    assert world.verified.status is ReviewStatus.APPROVED


async def test_changing_ones_mind_replaces_the_vote(world: World) -> None:
    await world.vote("u1")
    await world.vote("u2")
    first = await world.vote("u3", DOWN)
    assert world.verified.approvals == 2
    await world.use_case.execute(TENANT, first.message_id, UP, user_id="u3", comment="  ")
    assert world.verified.status is ReviewStatus.APPROVED
    assert len(world.feedback.items) == 3
    assert world.feedback.items[-1].comment is None


async def test_a_withdrawn_vote_lowers_the_count(world: World) -> None:
    vote = await world.vote("u1")
    await world.use_case.execute(TENANT, vote.message_id, DOWN, user_id="u1")
    assert (world.verified.status, world.verified.approvals) == (ReviewStatus.PENDING, 0)


async def test_a_pending_item_follows_the_newest_liked_answer(world: World) -> None:
    await world.vote("u1", message=answer("Within 7 days [1]."))
    await world.vote("u2", DOWN, message=answer("Within 9 days [1]."))
    assert world.verified.answer == "Within 7 days."
    newest = await world.vote("u3", message=answer("Within 14 days [1]."))
    assert world.verified.answer == "Within 14 days."
    assert world.verified.source_message_id == newest.message_id


async def test_the_newest_answer_counts_not_the_newest_click(world: World) -> None:
    old = await world.vote("u1", message=answer("Within 7 days [1]."))
    new = await world.vote("u2", message=answer("Within 14 days [1]."))
    await world.use_case.execute(TENANT, old.message_id, UP, user_id="u1", comment="yes!")
    assert (world.verified.answer, world.verified.approvals) == ("Within 14 days.", 2)

    # Nobody likes the new answer any more: back to the one that is still liked.
    await world.use_case.execute(TENANT, new.message_id, DOWN, user_id="u2")
    assert (world.verified.answer, world.verified.approvals) == ("Within 7 days.", 1)
    assert world.verified.source_message_id == old.message_id

    # An anonymous vote chooses the text too; it just does not count.
    await world.vote(None, message=answer("Within 30 days [1]."))
    assert (world.verified.answer, world.verified.approvals) == ("Within 30 days.", 1)


@pytest.mark.parametrize("status", [ReviewStatus.APPROVED, ReviewStatus.REJECTED])
async def test_votes_never_overrule_a_review(world: World, status: ReviewStatus) -> None:
    await world.vote("u1")
    reviewed = replace(world.verified, status=status, answer="Edited by an admin")
    await world.knowledge.save_verified_answer(reviewed)
    for user in ("u2", "u3", "u4"):
        await world.vote(user)
    assert world.verified == replace(reviewed, approvals=4)
    assert await world.indexed() == []


async def test_votes_neither_change_nor_approve_an_edited_item(world: World) -> None:
    await world.vote("u1")
    edited = replace(world.verified, answer="Within 7 days, unused.", edited=True)
    await world.knowledge.save_verified_answer(edited)
    for user in ("u2", "u3", "u4"):
        await world.vote(user, message=answer("Within 8 days [1]."))
    assert world.verified == replace(edited, approvals=4)
    assert world.verified.status is ReviewStatus.PENDING
    assert await world.indexed() == []


async def test_threshold_zero_leaves_approval_to_admins() -> None:
    world = World(threshold=0)
    for i in range(5):
        await world.vote(f"u{i}")
    assert (world.verified.status, world.verified.approvals) == (ReviewStatus.PENDING, 5)


async def test_a_hand_written_example_is_not_copied(world: World) -> None:
    seed = SQLExample(tenant_id=TENANT, question="Total orders?", sql=SQL)
    await world.knowledge.save_sql_example(seed)
    await world.vote("u1", message=answer(question="Total orders", route="sql", sql=f"{SQL};"))
    assert world.example == seed


async def test_a_failure_while_learning_keeps_the_vote_and_can_be_repaired(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing(texts: Any) -> Any:
        raise ServiceUnavailable("no model")

    with monkeypatch.context() as patch:
        patch.setattr(world.embedder, "embed_documents", failing)
        for user in ("u1", "u2", "u3"):
            await world.vote(user)
    assert len(world.feedback.items) == 3
    assert (world.verified.status, world.verified.approvals) == (ReviewStatus.PENDING, 3)

    await world.vote("u4")
    assert world.verified.status is ReviewStatus.APPROVED


# --------------------------------------------------------------------------- access


async def test_only_visible_answers_can_be_rated(world: World) -> None:
    conversation = Conversation(tenant_id=TENANT, user_id="u1")
    await world.conversations.save_conversation(conversation)
    mine = replace(answer(), conversation_id=conversation.id)
    question = replace(answer(role=Role.USER), conversation_id=conversation.id)
    for message in (mine, question):
        await world.conversations.add_message(message)

    for tenant, message_id, user in [
        (TENANT, "missing", "u1"),
        (TENANT, question.id, "u1"),
        (TENANT, mine.id, "u2"),
        (TENANT, mine.id, None),
        ("acme", mine.id, "u1"),
    ]:
        with pytest.raises(NotFound) as error:
            await world.use_case.execute(tenant, message_id, UP, user_id=user)
        assert conversation.id not in error.value.message
    assert world.feedback.items == []


async def test_tenants_learn_separately() -> None:
    ours, theirs = lesson_from(answer()), lesson_from(answer(tenant_id="acme"))
    assert ours is not None
    assert theirs is not None
    assert ours.id != theirs.id


# --------------------------------------------------------------------------- outdated answers


async def passage(world: World, chunk_id: str) -> tuple[Citation, ...]:
    """A stored chunk and the citation of it."""
    chunk = Chunk(id=chunk_id, tenant_id=TENANT, document_id="d", text="Returns", position=0)
    world.documents.chunks[chunk_id] = chunk
    return (Citation(index=1, title="Returns", chunk_id=chunk_id),)


async def test_votes_do_not_approve_an_answer_whose_source_has_changed() -> None:
    world = World(threshold=2)
    old = await passage(world, "old")
    await world.vote("u1", message=answer("Within 7 days [1].", citations=old))
    assert world.verified.outdated is False

    del world.documents.chunks["old"]  # the page was edited
    await world.vote("u2", message=answer("Within 7 days [1].", citations=old))
    item = world.verified
    assert (item.approvals, item.status, item.outdated) == (2, ReviewStatus.PENDING, True)
    assert await world.indexed() == []

    new = await passage(world, "new")
    await world.vote("u3", message=answer("Within 14 days [1].", citations=new))
    item = world.verified
    assert (item.answer, item.outdated) == ("Within 14 days.", False)
    assert item.status is ReviewStatus.PENDING  # u1 and u2 liked the text that is gone

    await world.vote("u1", message=answer("Within 14 days [1].", citations=new))
    assert world.verified.status is ReviewStatus.APPROVED


async def test_dislikes_of_the_old_text_do_not_count_against_the_new_one() -> None:
    world = World(threshold=2)
    old = await passage(world, "old")
    for user in ("u1", "u2"):
        await world.vote(user, Rating.DOWN, message=answer("Within 7 days [1].", citations=old))
    del world.documents.chunks["old"]
    new = await passage(world, "new")
    for user in ("u3", "u4"):
        await world.vote(user, message=answer("Within 14 days [1].", citations=new))
    assert world.verified.status is ReviewStatus.APPROVED


async def test_a_new_lesson_from_an_old_answer_is_outdated(world: World) -> None:
    gone = (Citation(index=1, title="Returns", chunk_id="gone"),)
    await world.vote("u1", message=answer(citations=gone))
    assert world.verified.outdated is True
