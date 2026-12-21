"""Use case: send learned answers back to review when the text they are based on is gone.

A verified answer is a copy: without this, "return within 7 days" would be served long after
the policy page says 14. Runs right before chunks are replaced or deleted. Chunks whose text
did not change keep their id (see ``IngestDocument``), so an answer is only affected if a
passage it *cites* changed, not by every edit of the page.

An admin who approves such an answer again confirms it. It is not questioned a second time,
because the old chunk ids are gone and cannot be removed again.
"""

from __future__ import annotations

from collections.abc import Collection

import structlog

from kbbot.application.learning.library import KnowledgeLibrary, LearnedItem
from kbbot.core.concurrency import KeyedLock
from kbbot.domain.models import KnowledgeKind, ReviewStatus, VerifiedAnswer
from kbbot.domain.ports import ConversationRepository

log = structlog.get_logger(__name__)


class FlagOutdatedAnswers:
    """Verified answers that cite removed chunks become pending and ``outdated``."""

    def __init__(
        self,
        *,
        library: KnowledgeLibrary,
        conversations: ConversationRepository,
        locks: KeyedLock | None = None,
    ) -> None:
        self._library = library
        self._conversations = conversations
        self._locks = KeyedLock() if locks is None else locks

    async def execute(self, tenant_id: str, chunk_ids: Collection[str]) -> int:
        """``chunk_ids`` are about to be removed. Returns how many answers were affected."""
        if not chunk_ids:
            return 0
        removed = set(chunk_ids)
        items = await self._library.items(tenant_id, KnowledgeKind.VERIFIED_ANSWER)
        sources = {i.id: i.source_message_id for i in items if i.source_message_id and _current(i)}
        messages = await self._conversations.get_messages(tenant_id, sorted(set(sources.values())))
        affected = {m.id for m in messages if removed & {c.chunk_id for c in m.citations}}
        flagged = 0
        for item_id, message_id in sources.items():
            if message_id not in affected:
                continue
            async with self._locks(item_id):  # a vote or a review may have changed it since
                item = await self._library.get(tenant_id, KnowledgeKind.VERIFIED_ANSWER, item_id)
                if (
                    isinstance(item, VerifiedAnswer)
                    and _current(item)
                    and item.source_message_id == message_id
                ):
                    await self._library.send_back(item)
                    flagged += 1
        if flagged:
            log.warning("learning.answers_outdated", count=flagged)
        return flagged


def _current(item: LearnedItem) -> bool:
    return (
        isinstance(item, VerifiedAnswer)
        and item.status is not ReviewStatus.REJECTED
        and not item.outdated
    )
