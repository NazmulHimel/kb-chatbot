"""Use case: an admin approves, rejects or edits what the bot has learned.

* **Approve** puts the item into the index. It also works on a rejected item (a change of
  mind) and on an approved one (it is indexed again).
* **Reject** takes it out of the index. Later votes do not bring it back.
* **Edit** keeps the status. An approved item is indexed again; a pending one still needs
  approval, but from then on only by an admin: votes neither change nor approve it.

A vote can give a pending item a newer text at any time, and another admin can change any item.
So the caller can say which version was read: ``seen`` is its ``updated_at``, and if the item has
changed since, nothing happens and :class:`Conflict` is raised. More votes alone are not a change.

SQL is checked and test-run before it is approved or saved, because the example is shown to
the model as a query that works.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

import structlog

from kbbot.application.learning.library import KnowledgeLibrary, LearnedItem
from kbbot.application.sql.check import CheckSQL
from kbbot.core.concurrency import KeyedLock
from kbbot.core.errors import Conflict, NotFound
from kbbot.domain.models import KnowledgeKind, ReviewStatus, SQLExample, VerifiedAnswer, utcnow

log = structlog.get_logger(__name__)


class ReviewKnowledge:
    """Admin decisions about verified answers and SQL examples (told apart by ``kind``)."""

    def __init__(
        self, *, library: KnowledgeLibrary, check_sql: CheckSQL, locks: KeyedLock | None = None
    ) -> None:
        self._library = library
        self._check_sql = check_sql
        self._locks = KeyedLock() if locks is None else locks

    async def items(
        self, tenant_id: str, kind: KnowledgeKind, status: ReviewStatus | None = None
    ) -> list[LearnedItem]:
        """Most votes first, then the most recently changed."""
        items = await self._library.items(tenant_id, kind, status)
        return sorted(items, key=lambda i: (i.approvals, i.updated_at, i.id), reverse=True)

    async def approve(
        self,
        tenant_id: str,
        kind: KnowledgeKind,
        item_id: str,
        *,
        seen: datetime | None = None,
    ) -> LearnedItem:
        async with self._locks(item_id):
            item = await self._get(tenant_id, kind, item_id, seen)
            if isinstance(item, SQLExample):
                await self._check_sql.execute(tenant_id, item.sql)
            return await self._library.approve(item)

    async def reject(
        self,
        tenant_id: str,
        kind: KnowledgeKind,
        item_id: str,
        *,
        seen: datetime | None = None,
    ) -> LearnedItem:
        async with self._locks(item_id):
            return await self._library.reject(await self._get(tenant_id, kind, item_id, seen))

    async def edit(
        self,
        tenant_id: str,
        kind: KnowledgeKind,
        item_id: str,
        *,
        question: str | None = None,
        text: str | None = None,
        seen: datetime | None = None,
    ) -> LearnedItem:
        """``text`` is the answer or the SQL; None leaves a field as it is."""
        async with self._locks(item_id):
            item = await self._get(tenant_id, kind, item_id, seen)
            changed = _edited(item, question, text)
            if changed == item:
                return item
            if isinstance(changed, SQLExample) and text is not None:
                await self._check_sql.execute(tenant_id, changed.sql)
            changed = replace(changed, edited=True, updated_at=utcnow())
            log.info("learning.edited", kind=str(kind), item_id=item_id)
            if changed.status is ReviewStatus.APPROVED:
                return await self._library.approve(changed)
            await self._library.save(changed)
            return changed

    async def _get(
        self, tenant_id: str, kind: KnowledgeKind, item_id: str, seen: datetime | None
    ) -> LearnedItem:
        item = await self._library.get(tenant_id, kind, item_id)
        if item is None:
            name = "Verified answer" if kind is KnowledgeKind.VERIFIED_ANSWER else "SQL example"
            raise NotFound(f"{name} {item_id!r} not found")
        if seen is not None and seen != item.updated_at:
            raise Conflict("The item has changed since you read it. Please check it again.")
        return item


def _edited(item: LearnedItem, question: str | None, text: str | None) -> LearnedItem:
    new_question = item.question if question is None else " ".join(question.split())
    if isinstance(item, VerifiedAnswer):
        answer = item.answer if text is None else text.strip()
        return replace(item, question=new_question, answer=answer)
    return replace(item, question=new_question, sql=item.sql if text is None else text.strip())
