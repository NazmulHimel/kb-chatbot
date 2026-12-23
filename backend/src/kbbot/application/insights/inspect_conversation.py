"""Use case: one conversation of any user, with what the answers were made from.

Only for admins: unlike :func:`find_conversation` it does not ask whose conversation it is.
The passages are read as they are **now**. One that was deleted or replaced since is listed
without text; its citation still holds the start of what the model saw.
"""

from __future__ import annotations

from dataclasses import dataclass

from kbbot.core.errors import NotFound
from kbbot.domain.models import Conversation, Feedback, KnowledgeKind, Message
from kbbot.domain.ports import (
    ConversationRepository,
    DocumentRepository,
    FeedbackRepository,
    KnowledgeRepository,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class UsedPassage:
    """A source the model was given. ``index`` is its number in the answer, ``[index]``.
    ``kind`` and ``text`` are None if it is gone."""

    id: str
    index: int
    cited: bool
    kind: KnowledgeKind | None = None
    title: str | None = None
    uri: str | None = None
    text: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class InspectedMessage:
    message: Message
    passages: tuple[UsedPassage, ...] = ()
    votes: tuple[Feedback, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class InspectedConversation:
    conversation: Conversation
    messages: tuple[InspectedMessage, ...]  # oldest first
    has_more: bool  # there are older ones


@dataclass(frozen=True, slots=True, kw_only=True)
class _Source:
    kind: KnowledgeKind
    title: str
    uri: str | None
    text: str


class InspectConversation:
    """Open a conversation for debugging."""

    def __init__(
        self,
        *,
        conversations: ConversationRepository,
        documents: DocumentRepository,
        knowledge: KnowledgeRepository,
        feedback: FeedbackRepository,
    ) -> None:
        self._conversations = conversations
        self._documents = documents
        self._knowledge = knowledge
        self._feedback = feedback

    async def execute(
        self, tenant_id: str, conversation_id: str, *, limit: int
    ) -> InspectedConversation:
        """With its last ``limit`` messages; :class:`NotFound` if the tenant has no such one."""
        conversation = await self._conversations.get_conversation(tenant_id, conversation_id)
        if conversation is None:
            raise NotFound(f"Conversation {conversation_id!r} not found")
        messages = await self._conversations.list_messages(
            tenant_id, conversation.id, limit=limit + 1
        )
        shown = messages[-limit:]
        sources = await self._sources(tenant_id, {i for m in shown for i in _source_ids(m)})
        votes: dict[str, list[Feedback]] = {}
        for vote in await self._feedback.list_for_messages(tenant_id, [m.id for m in shown]):
            votes.setdefault(vote.message_id, []).append(vote)
        return InspectedConversation(
            conversation=conversation,
            messages=tuple(
                InspectedMessage(
                    message=m, passages=_passages(m, sources), votes=tuple(votes.get(m.id, ()))
                )
                for m in shown
            ),
            has_more=len(messages) > limit,
        )

    async def _sources(self, tenant_id: str, ids: set[str]) -> dict[str, _Source]:
        """Passages and learned answers by id: an answer stores both in one list."""
        chunks = await self._documents.get_chunks(tenant_id, sorted(ids))
        documents = {
            document_id: await self._documents.get_document(tenant_id, document_id)
            for document_id in {c.document_id for c in chunks}
        }
        found: dict[str, _Source] = {}
        for chunk in chunks:
            if document := documents[chunk.document_id]:
                found[chunk.id] = _Source(
                    kind=KnowledgeKind.CHUNK,
                    title=document.title,
                    uri=document.uri,
                    text=chunk.text,
                )
        rest = sorted(ids - found.keys())
        for answer in await self._knowledge.get_verified_answers(tenant_id, rest):
            found[answer.id] = _Source(
                kind=KnowledgeKind.VERIFIED_ANSWER,
                title=answer.question,
                uri=None,
                text=answer.answer,
            )
        return found


def _source_ids(message: Message) -> list[str]:
    return list(message.metadata.get("chunk_ids") or ())


def _passages(message: Message, sources: dict[str, _Source]) -> tuple[UsedPassage, ...]:
    # The answer prompt numbers its documents from 1 in this order.
    cited = {c.index: c for c in message.citations}
    passages = []
    for index, id_ in enumerate(_source_ids(message), start=1):
        source, citation = sources.get(id_), cited.get(index)
        passages.append(
            UsedPassage(
                id=id_,
                index=index,
                cited=citation is not None,
                kind=source.kind if source else None,
                title=source.title if source else citation.title if citation else None,
                uri=source.uri if source else citation.uri if citation else None,
                text=source.text if source else None,
            )
        )
    return tuple(passages)
