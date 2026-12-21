"""What :class:`AnswerQuestion` yields while it answers (the API turns these into SSE).

Order: ``Meta`` first, then ``SqlBlock`` if shop data is used, ``Token`` (one or more),
``Citations`` if the answer cites sources, and ``Done`` last. A failure after ``Meta`` ends
the stream with ``Error`` instead of ``Done``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from kbbot.domain.models import Citation, Language, Route


@dataclass(frozen=True, slots=True, kw_only=True)
class Meta:
    """How the question will be answered. ``route`` is None for a refused question."""

    conversation_id: str
    message_id: str  # of the assistant's answer, once saved
    language: Language
    route: Route | None


@dataclass(frozen=True, slots=True)
class Token:
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SqlBlock:
    """The query (as the model wrote it, without the tenant filter) and its rows."""

    sql: str
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool


@dataclass(frozen=True, slots=True)
class Citations:
    """The sources the answer refers to as ``[n]``."""

    items: tuple[Citation, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Done:
    """The answer is complete and saved. ``answered`` is False for "I don't know"."""

    message_id: str
    answered: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Error:
    code: str
    message: str


ChatEvent = Meta | Token | SqlBlock | Citations | Done | Error
