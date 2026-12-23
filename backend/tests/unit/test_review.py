from dataclasses import replace
from datetime import datetime, timedelta
from typing import cast

import pytest

from kbbot.application.learning.library import KnowledgeLibrary, LearnedItem
from kbbot.application.learning.review import ReviewKnowledge
from kbbot.application.sql.check import CheckSQL
from kbbot.core.errors import Conflict, NotFound, ServiceUnavailable, UnsafeSQL, ValidationFailed
from kbbot.domain.models import KnowledgeKind, ReviewStatus, SQLExample, VerifiedAnswer
from tests.fakes import FakeEmbedder, InMemoryKnowledgeRepository, InMemoryVectorStore

TENANT = "demo"
ANSWER, EXAMPLE = KnowledgeKind.VERIFIED_ANSWER, KnowledgeKind.SQL_EXAMPLE
PENDING, APPROVED, REJECTED = ReviewStatus.PENDING, ReviewStatus.APPROVED, ReviewStatus.REJECTED


class StubCheck:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.error: Exception | None = None

    async def execute(self, tenant_id: str, sql: str) -> None:
        self.calls.append((tenant_id, sql))
        if self.error:
            raise self.error


class World:
    def __init__(self) -> None:
        self.knowledge = InMemoryKnowledgeRepository()
        self.vectors = InMemoryVectorStore()
        self.embedder = FakeEmbedder()
        self.check = StubCheck()
        self.library = KnowledgeLibrary(
            knowledge=self.knowledge, embedder=self.embedder, vectors=self.vectors
        )
        self.review = ReviewKnowledge(library=self.library, check_sql=cast(CheckSQL, self.check))

    async def add(self, kind: KnowledgeKind, status: ReviewStatus = PENDING) -> str:
        item: LearnedItem
        if kind is ANSWER:
            item = VerifiedAnswer(tenant_id=TENANT, question="Return window?", answer="7 days")
        else:
            item = SQLExample(tenant_id=TENANT, question="Total orders", sql="SELECT 1")
        if status is APPROVED:
            await self.library.approve(item)
        else:
            await self.library.save(replace(item, status=status))
        return item.id

    @property
    def indexed(self) -> dict[str, str]:
        """Indexed question by item id."""
        return {r.id: r.text for r in self.vectors.records.values()}


@pytest.fixture
def world() -> World:
    return World()


@pytest.mark.parametrize("kind", [ANSWER, EXAMPLE])
@pytest.mark.parametrize("status", list(ReviewStatus))
async def test_approve_and_reject_from_any_status(
    world: World, kind: KnowledgeKind, status: ReviewStatus
) -> None:
    item_id = await world.add(kind, status)
    approved = await world.review.approve(TENANT, kind, item_id)
    assert (approved.status, approved.edited) == (APPROVED, False)
    assert await world.library.get(TENANT, kind, item_id) == approved
    assert list(world.indexed) == [item_id]
    assert world.vectors.records[item_id].kind is kind

    rejected = await world.review.reject(TENANT, kind, item_id)
    assert rejected.status is REJECTED
    assert await world.library.get(TENANT, kind, item_id) == rejected
    assert world.indexed == {}
    assert (await world.review.reject(TENANT, kind, item_id)).status is REJECTED


@pytest.mark.parametrize("status", list(ReviewStatus))
async def test_edit_keeps_the_status_and_reindexes_only_approved_items(
    world: World, status: ReviewStatus
) -> None:
    item_id = await world.add(ANSWER, status)
    before = await world.library.get(TENANT, ANSWER, item_id)
    item = await world.review.edit(
        TENANT, ANSWER, item_id, question=" Return\nperiod? ", text=" 14 days\n"
    )
    assert before is not None
    assert isinstance(item, VerifiedAnswer)
    assert (item.question, item.answer) == ("Return period?", "14 days")
    assert (item.status, item.edited) == (status, True)
    assert item.updated_at >= before.updated_at
    assert await world.library.get(TENANT, ANSWER, item_id) == item
    assert world.indexed == ({item_id: "Return period?"} if status is APPROVED else {})


async def test_edit_changes_only_the_given_fields(world: World) -> None:
    item_id = await world.add(ANSWER)
    item = await world.review.edit(TENANT, ANSWER, item_id, text="8 days")
    assert (item.question, cast(VerifiedAnswer, item).answer) == ("Return window?", "8 days")
    assert await world.review.edit(TENANT, ANSWER, item_id, text="8 days ") is item  # no change
    for blank in ({"question": " "}, {"text": ""}):
        with pytest.raises(ValidationFailed):
            await world.review.edit(TENANT, ANSWER, item_id, **blank)
    assert await world.library.get(TENANT, ANSWER, item_id) == item


async def test_sql_is_checked_before_it_is_approved_or_saved(world: World) -> None:
    item_id = await world.add(EXAMPLE)
    before = await world.library.get(TENANT, EXAMPLE, item_id)
    world.check.error = UnsafeSQL("Only SELECT queries are allowed")
    with pytest.raises(UnsafeSQL):
        await world.review.approve(TENANT, EXAMPLE, item_id)
    with pytest.raises(UnsafeSQL):
        await world.review.edit(TENANT, EXAMPLE, item_id, text="DROP TABLE orders")
    assert await world.library.get(TENANT, EXAMPLE, item_id) == before
    assert world.indexed == {}
    assert world.check.calls == [(TENANT, "SELECT 1"), (TENANT, "DROP TABLE orders")]

    # Neither a new question nor a rejection depends on the query.
    assert (await world.review.edit(TENANT, EXAMPLE, item_id, question="Orders?")).edited
    assert (await world.review.reject(TENANT, EXAMPLE, item_id)).status is REJECTED
    assert len(world.check.calls) == 2


@pytest.mark.parametrize("action", ["approve", "edit"])
async def test_nothing_changes_when_the_model_is_missing(
    world: World, action: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    status = PENDING if action == "approve" else APPROVED
    item_id = await world.add(ANSWER, status)
    before, indexed = await world.library.get(TENANT, ANSWER, item_id), world.indexed

    async def failing(texts: object) -> list[list[float]]:
        raise ServiceUnavailable("no model")

    monkeypatch.setattr(world.embedder, "embed_documents", failing)
    if action == "approve":
        change = world.review.approve(TENANT, ANSWER, item_id)
    else:
        change = world.review.edit(TENANT, ANSWER, item_id, question="New?")
    with pytest.raises(ServiceUnavailable):
        await change
    assert await world.library.get(TENANT, ANSWER, item_id) == before
    assert world.indexed == indexed


@pytest.mark.parametrize("action", ["approve", "reject", "edit"])
async def test_only_the_version_that_was_read_is_changed(world: World, action: str) -> None:
    item_id = await world.add(ANSWER)
    seen = await world.library.get(TENANT, ANSWER, item_id)
    assert isinstance(seen, VerifiedAnswer)
    newer = replace(seen, answer="14 days", updated_at=seen.updated_at + timedelta(seconds=1))
    await world.library.save(newer)

    async def change(version: datetime) -> LearnedItem:
        if action == "approve":
            return await world.review.approve(TENANT, ANSWER, item_id, seen=version)
        if action == "reject":
            return await world.review.reject(TENANT, ANSWER, item_id, seen=version)
        return await world.review.edit(TENANT, ANSWER, item_id, text="8 days", seen=version)

    with pytest.raises(Conflict):
        await change(seen.updated_at)
    assert (await world.library.get(TENANT, ANSWER, item_id), world.indexed) == (newer, {})
    status = {"approve": APPROVED, "reject": REJECTED, "edit": PENDING}[action]
    assert (await change(newer.updated_at)).status is status


async def test_items_of_other_tenants_and_kinds_are_not_found(world: World) -> None:
    item_id = await world.add(ANSWER, APPROVED)
    for tenant, kind in (("acme", ANSWER), (TENANT, EXAMPLE)):
        for call in (world.review.approve, world.review.reject, world.review.edit):
            with pytest.raises(NotFound):
                await call(tenant, kind, item_id)
    assert list(world.indexed) == [item_id]


async def test_the_review_queue_starts_with_the_most_votes(world: World) -> None:
    ids = [await world.add(ANSWER) for _ in range(3)]
    for item_id, approvals in zip(ids, (1, 2, 1), strict=True):
        item = await world.knowledge.get_verified_answer(TENANT, item_id)
        assert item is not None
        await world.library.save(replace(item, approvals=approvals))
    rejected = await world.add(ANSWER, REJECTED)
    queue = await world.review.items(TENANT, ANSWER, PENDING)
    assert [i.id for i in queue] == [ids[1], ids[2], ids[0]]
    assert len(await world.review.items(TENANT, ANSWER)) == 4
    assert [i.id for i in await world.review.items(TENANT, ANSWER, REJECTED)] == [rejected]
