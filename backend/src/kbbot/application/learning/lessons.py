"""What an answer can teach: a verified answer, a Text-to-SQL example, or nothing.

A lesson's id is derived from its content, so the same question asked by different users in
different conversations leads to the same item. That is what lets votes add up: a single
message is only ever seen by the one user whose conversation it is in.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from kbbot.application.chat.text import fold, strip_citations
from kbbot.core.pii import mask_pii
from kbbot.domain.models import KnowledgeKind, Message, Role, Route

_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "kbbot:learned")
_LEARNABLE_ROUTES = frozenset({Route.RAG, Route.SQL, Route.HYBRID})
# Listed, because Bangla vowel signs are not "word characters" either: \W would cut them off.
_EDGE_PUNCTUATION = " ?!.,;:…।॥\"'“”‘’*-–—"  # noqa: RUF001


@dataclass(frozen=True, slots=True, kw_only=True)
class Lesson:
    """``text`` is the answer (without citation marks) or the SQL; ``chunk_ids`` are the
    passages an answer cites."""

    kind: KnowledgeKind  # VERIFIED_ANSWER or SQL_EXAMPLE
    id: str
    tenant_id: str
    message_id: str
    question: str
    text: str
    chunk_ids: tuple[str, ...] = ()


def question_key(question: str) -> str:
    """Equal for questions that differ only in case, spacing or punctuation at the ends."""
    return fold(question).strip(_EDGE_PUNCTUATION)


def sql_key(sql: str) -> str:
    return " ".join(sql.split()).rstrip("; ")


def lesson_from(message: Message) -> Lesson | None:
    """The lesson of a good answer, or None if it must not be reused.

    * An answer that used the shop database is only right for that moment ("delivered", "191
      orders"), so the reusable part is its query. This includes hybrid answers.
    * Any other answer is reused as text, if it cites its sources. One that was itself built
      on a verified answer teaches nothing new.
    * Refusals, small talk, "I don't know", broken-off answers and questions with personal
      data (they would be shown to other customers) teach nothing.
    """
    meta = message.metadata
    question = " ".join(str(meta.get("standalone_question") or "").split())
    if (
        message.role is not Role.ASSISTANT
        or meta.get("route") not in _LEARNABLE_ROUTES
        or meta.get("answered") is not True
        or meta.get("error")
        or not question_key(question)
        or mask_pii(question) != question
    ):
        return None
    sql = str(meta.get("sql") or "").strip()
    chunk_ids: tuple[str, ...] = ()
    if sql:
        kind, text, key = (
            KnowledgeKind.SQL_EXAMPLE,
            sql,
            f"{question_key(question)}\n{sql_key(sql)}",
        )
    else:
        kind, text = KnowledgeKind.VERIFIED_ANSWER, strip_citations(message.content)
        key = question_key(question)
        chunk_ids = tuple(c.chunk_id for c in message.citations if c.chunk_id)
        if meta.get("from_verified") or not message.citations or not text:
            return None
    return Lesson(
        kind=kind,
        id=str(uuid.uuid5(_NAMESPACE, f"{message.tenant_id}\n{kind}\n{key}")),
        tenant_id=message.tenant_id,
        message_id=message.id,
        question=question,
        text=text,
        chunk_ids=chunk_ids,
    )
