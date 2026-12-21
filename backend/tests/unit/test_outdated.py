from dataclasses import replace

import pytest

from kbbot.application.learning.library import KnowledgeLibrary
from kbbot.application.learning.outdated import FlagOutdatedAnswers
from kbbot.domain.models import (
    Citation,
    KnowledgeKind,
    Message,
    ReviewStatus,
    Role,
    VerifiedAnswer,
)
from tests.fakes import (
    FakeEmbedder,
    InMemoryConversationRepository,
    InMemoryKnowledgeRepository,
    InMemoryVectorStore,
)

TENANT = "demo"
PENDING, APPROVED, REJECTED = ReviewStatus.PENDING, ReviewStatus.APPROVED, ReviewStatus.REJECTED


class World:
    def __init__(self) -> None:
        self.knowledge = InMemoryKnowledgeRepository()
        self.vectors = InMemoryVectorStore()
        self.conversations = InMemoryConversationRepository()
        self.library = KnowledgeLibrary(
            knowledge=self.knowledge, embedder=FakeEmbedder(), vectors=self.vectors
        )
        self.flag = FlagOutdatedAnswers(library=self.library, conversations=self.conversations)

    async def learned(
        self,
        *chunks: str | None,
        status: ReviewStatus = APPROVED,
        tenant: str = TENANT,
        edited: bool = False,
    ) -> str:
        """An answer learned from a message that cites ``chunks``."""
        message = Message(
            tenant_id=tenant,
            conversation_id="c",
            role=Role.ASSISTANT,
            content="7 days [1].",
            citations=tuple(
                Citation(index=i, title="Returns", chunk_id=c) for i, c in enumerate(chunks, 1)
            ),
        )
        await self.conversations.add_message(message)
        item = VerifiedAnswer(
            tenant_id=tenant,
            question="Return window?",
            answer="7 days.",
            source_message_id=message.id,
            edited=edited,
        )
        if status is APPROVED:
            await self.library.approve(item)
        else:
            await self.library.save(replace(item, status=status))
        return item.id

    async def state(self, item_id: str) -> tuple[ReviewStatus, bool, bool]:
        """Status, outdated, indexed."""
        item = self.knowledge.answers[item_id]
        return item.status, item.outdated, item_id in self.vectors.records


@pytest.fixture
def world() -> World:
    return World()


async def test_answers_that_cite_a_removed_passage_go_back_to_review(world: World) -> None:
    affected = await world.learned("a", "b")
    edited = await world.learned("b", edited=True)
    waiting = await world.learned("b", status=PENDING)
    other = await world.learned("a", None)
    rejected = await world.learned("b", status=REJECTED)
    foreign = await world.learned("b", tenant="acme")
    before = world.knowledge.answers[affected]

    assert await world.flag.execute(TENANT, {"b", "x"}) == 3
    for item_id in (affected, edited, waiting):
        assert await world.state(item_id) == (PENDING, True, False)
    assert await world.state(other) == (APPROVED, False, True)
    assert await world.state(rejected) == (REJECTED, False, False)
    assert await world.state(foreign) == (APPROVED, False, True)
    after = world.knowledge.answers[affected]
    assert after.updated_at > before.updated_at  # an admin who read the old version gets a 409


async def test_an_answer_an_admin_confirms_is_not_questioned_again(world: World) -> None:
    item_id = await world.learned("a", "b")
    await world.flag.execute(TENANT, {"a"})
    item = await world.library.get(TENANT, KnowledgeKind.VERIFIED_ANSWER, item_id)
    assert item is not None
    await world.library.approve(item)
    assert await world.state(item_id) == (APPROVED, False, True)

    assert await world.flag.execute(TENANT, {"new-1", "new-2"}) == 0  # the page changes again
    assert await world.state(item_id) == (APPROVED, False, True)


async def test_nothing_removed_or_learned(world: World) -> None:
    assert await world.flag.execute(TENANT, {"a"}) == 0
    item = VerifiedAnswer(tenant_id=TENANT, question="Q", answer="A")  # written by hand
    await world.library.approve(item)
    await world.learned("a")
    assert await world.flag.execute(TENANT, set()) == 0
    assert await world.state(item.id) == (APPROVED, False, True)


async def test_a_change_made_meanwhile_wins(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    item_id = await world.learned("a")
    get_messages = world.conversations.get_messages

    async def rejected_meanwhile(tenant_id: str, ids: list[str]) -> list[Message]:
        await world.library.reject(world.knowledge.answers[item_id])
        return await get_messages(tenant_id, ids)

    monkeypatch.setattr(world.conversations, "get_messages", rejected_meanwhile)
    assert await world.flag.execute(TENANT, {"a"}) == 0
    assert await world.state(item_id) == (REJECTED, False, False)
