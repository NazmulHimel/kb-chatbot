"""Use case: a thumbs up or down on an answer, and what the bot learns from it.

A thumbs-up creates a **pending** verified answer or SQL example (see
:mod:`kbbot.application.learning.lessons`). It is approved, and only then used for other
answers, by an admin or once enough different users agree:

* Votes are counted per question, over all conversations. Each user counts once, with their
  latest vote; votes without a user id are stored but never counted.
* Votes against count too: up-votes minus down-votes must reach ``auto_approve_threshold``
  (0 turns automatic approval off).
* While an item is pending it follows the newest up-voted answer, so an answer from before a
  policy change is not the one that gets approved. If the passages that answer cites have
  changed since, the item is ``outdated`` and votes do not approve it. Votes on such an answer
  do not count for (or against) a newer text either.
* Items that are approved, rejected or edited by an admin are settled: votes only update their
  count.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import structlog

from kbbot.application.chat.conversations import find_conversation
from kbbot.application.learning.lessons import Lesson, lesson_from, question_key, sql_key
from kbbot.application.learning.library import KnowledgeLibrary, LearnedItem
from kbbot.core.concurrency import KeyedLock
from kbbot.core.errors import NotFound
from kbbot.domain.models import (
    Feedback,
    KnowledgeKind,
    Message,
    Rating,
    ReviewStatus,
    Role,
    SQLExample,
    VerifiedAnswer,
    utcnow,
)
from kbbot.domain.ports import ConversationRepository, DocumentRepository, FeedbackRepository

log = structlog.get_logger(__name__)


class RecordFeedback:
    """Store a rating and learn from it."""

    def __init__(
        self,
        *,
        conversations: ConversationRepository,
        feedback: FeedbackRepository,
        documents: DocumentRepository,
        library: KnowledgeLibrary,
        auto_approve_threshold: int = 3,
        locks: KeyedLock | None = None,
    ) -> None:
        if auto_approve_threshold < 0:
            raise ValueError("auto_approve_threshold must be >= 0")
        self._conversations = conversations
        self._feedback = feedback
        self._documents = documents
        self._library = library
        self._threshold = auto_approve_threshold
        self._locks = KeyedLock() if locks is None else locks

    async def execute(
        self,
        tenant_id: str,
        message_id: str,
        rating: Rating,
        *,
        user_id: str | None = None,
        comment: str | None = None,
    ) -> Feedback:
        """Replaces the user's earlier rating of the message. :class:`NotFound` if the message
        is not an answer in a conversation this user can see."""
        message = await self._answer(tenant_id, message_id, user_id)
        lesson = lesson_from(message)
        feedback = Feedback(
            tenant_id=tenant_id,
            message_id=message.id,
            rating=rating,
            comment=(comment or "").strip() or None,
            user_id=user_id,
            knowledge_id=lesson.id if lesson else None,
        )
        await self._feedback.save(feedback)
        log.info("feedback.saved", message_id=message.id, rating=str(rating))
        if lesson is not None:
            try:
                async with self._locks(lesson.id):
                    await self._learn(lesson, rating)
            except Exception as exc:  # the rating is saved; the next vote learns again
                log.error("learning.failed", item_id=lesson.id, exc_info=exc)
        return feedback

    async def _answer(self, tenant_id: str, message_id: str, user_id: str | None) -> Message:
        message = await self._conversations.get_message(tenant_id, message_id)
        missing = NotFound(f"Answer {message_id!r} not found")
        if message is None or message.role is not Role.ASSISTANT:
            raise missing
        try:
            await find_conversation(
                self._conversations, tenant_id, message.conversation_id, user_id
            )
        except NotFound:
            raise missing from None  # without the id of somebody else's conversation
        return message

    async def _learn(self, lesson: Lesson, rating: Rating) -> None:
        votes = await self._feedback.list_for_knowledge(lesson.tenant_id, lesson.id)
        ups, _ = count_votes(votes)
        stored = await self._library.get(lesson.tenant_id, lesson.kind, lesson.id)
        if stored is None:
            if rating is Rating.DOWN or await self._already_known(lesson):
                return
            liked = await self._newest_liked(votes, lesson) or lesson
            item = _new_item(liked, ups, outdated=await self._outdated(liked))
        elif stored.status is ReviewStatus.PENDING and not stored.edited:
            newest = await self._newest_liked(votes, lesson)
            outdated = newest is not None and await self._outdated(newest)
            item = _follow(stored, newest, ups, outdated=outdated)
        else:
            item = replace(stored, approvals=ups)
        if item != stored:
            await self._library.save(item)
        if (
            item.status is ReviewStatus.PENDING
            and not item.edited
            and not (isinstance(item, VerifiedAnswer) and item.outdated)
            and rating is Rating.UP
            and self._threshold > 0
        ):
            ups, downs = count_votes(await self._current(lesson, votes))
            if ups - downs >= self._threshold:
                await self._library.approve(item)

    async def _newest_liked(self, votes: Sequence[Feedback], lesson: Lesson) -> Lesson | None:
        """The lesson of the newest answer that somebody still likes, or None.

        By the age of the answer, not of the vote: a late click on an old answer must not bring
        its text back. Message ids are UUIDv7, so they sort by time.
        """
        liked = max((v.message_id for v in votes if v.rating is Rating.UP), default=None)
        if liked is None or liked == lesson.message_id:
            return lesson if liked else None
        message = await self._conversations.get_message(lesson.tenant_id, liked)
        return lesson_from(message) if message else None

    async def _outdated(self, lesson: Lesson) -> bool:
        """A passage it cites has changed since or is gone: unchanged ones keep their id."""
        cited = set(lesson.chunk_ids)
        found = await self._documents.get_chunks(lesson.tenant_id, sorted(cited))
        return len(found) < len(cited)

    async def _current(self, lesson: Lesson, votes: Sequence[Feedback]) -> Sequence[Feedback]:
        """The votes on answers whose cited passages are still there, unchanged."""
        if lesson.kind is KnowledgeKind.SQL_EXAMPLE:
            return votes
        ids = sorted({v.message_id for v in votes})
        messages = await self._conversations.get_messages(lesson.tenant_id, ids)
        cited = {m.id: {c.chunk_id for c in m.citations if c.chunk_id} for m in messages}
        chunk_ids = sorted(set().union(*cited.values()))
        found = {c.id for c in await self._documents.get_chunks(lesson.tenant_id, chunk_ids)}
        return [v for v in votes if cited.get(v.message_id, set()) <= found]

    async def _already_known(self, lesson: Lesson) -> bool:
        """A hand-written example with the same question and query: no second copy."""
        if lesson.kind is not KnowledgeKind.SQL_EXAMPLE:
            return False
        wanted = (question_key(lesson.question), sql_key(lesson.text))
        examples = await self._library.items(lesson.tenant_id, lesson.kind)
        return any(
            (question_key(e.question), sql_key(e.sql)) == wanted
            for e in examples
            if isinstance(e, SQLExample)
        )


def count_votes(votes: Sequence[Feedback]) -> tuple[int, int]:
    """Users for and against, by each user's latest vote (``votes`` is oldest first)."""
    latest = {v.user_id: v.rating for v in votes if v.user_id is not None}
    ups = sum(rating is Rating.UP for rating in latest.values())
    return ups, len(latest) - ups


def _new_item(lesson: Lesson, approvals: int, *, outdated: bool) -> LearnedItem:
    if lesson.kind is KnowledgeKind.VERIFIED_ANSWER:
        return VerifiedAnswer(
            id=lesson.id,
            tenant_id=lesson.tenant_id,
            question=lesson.question,
            answer=lesson.text,
            source_message_id=lesson.message_id,
            approvals=approvals,
            outdated=outdated,
        )
    return SQLExample(
        id=lesson.id,
        tenant_id=lesson.tenant_id,
        question=lesson.question,
        sql=lesson.text,
        source_message_id=lesson.message_id,
        approvals=approvals,
    )


def _follow(
    item: LearnedItem, lesson: Lesson | None, approvals: int, *, outdated: bool
) -> LearnedItem:
    """The pending ``item`` with the text of ``lesson`` (unchanged without one)."""
    if lesson is None:
        return replace(item, approvals=approvals)
    text = item.answer if isinstance(item, VerifiedAnswer) else item.sql
    same = (item.question, text) == (lesson.question, lesson.text)
    updated_at = item.updated_at if same else utcnow()
    if isinstance(item, VerifiedAnswer):
        return replace(
            item,
            question=lesson.question,
            answer=lesson.text,
            source_message_id=lesson.message_id,
            approvals=approvals,
            outdated=outdated,
            updated_at=updated_at,
        )
    return replace(
        item,
        question=lesson.question,
        sql=lesson.text,
        source_message_id=lesson.message_id,
        approvals=approvals,
        updated_at=updated_at,
    )
