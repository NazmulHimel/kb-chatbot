"""Turn a follow-up ("and when will it arrive?") into a standalone question.

Retrieval, routing and SQL generation see one question, not the conversation, so a follow-up
must carry its own context. The last ``history_messages`` user and assistant messages and the
new question go to the model (``rewrite`` + ``rewrite_input`` prompts, ``complete_json``).

* **No history, no model call:** the first question of a conversation is used as it is.
* **History is data:** it is quoted inside the user message, not replayed as chat turns, and
  long assistant answers are cut, so old text cannot steer the model or flood the prompt.
* **Best effort:** if the model fails, returns nothing, or returns something far longer than
  a question, the original question is used. Rewriting improves answers but is never a
  reason for a chat to fail.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import structlog
from pydantic import BaseModel, Field

from kbbot.core.errors import LLM_ERRORS
from kbbot.core.logging import log_step
from kbbot.domain.models import LLMMessage, Message, Role, UsageCollector
from kbbot.domain.ports import LLMPort
from kbbot.prompts import render_prompt

log = structlog.get_logger(__name__)

MAX_HISTORY_CHARS = 1000  # per message
MAX_GROWTH = 500  # a rewrite may add this many characters of context to the question
_SPEAKERS = {Role.USER: "Customer", Role.ASSISTANT: "Assistant"}


class StandaloneQuestion(BaseModel):
    """What the model returns for the ``rewrite`` prompt."""

    question: str = Field(description="The latest message as a standalone question")


@dataclass(frozen=True, slots=True, kw_only=True)
class RewrittenQuestion:
    """The question to work with; ``rewritten`` is True when the model changed it."""

    question: str
    original: str
    rewritten: bool = False


@dataclass(frozen=True, slots=True)
class _Line:
    speaker: str
    text: str


class RewriteQuestion:
    """Make a follow-up question standalone using the recent conversation."""

    def __init__(self, *, llm: LLMPort, history_messages: int = 6) -> None:
        if history_messages < 0:
            raise ValueError("history_messages must be >= 0")
        self._llm = llm
        self._history_messages = history_messages

    async def execute(
        self, question: str, history: Sequence[Message], *, usage: UsageCollector | None = None
    ) -> RewrittenQuestion:
        """``history`` is the conversation before ``question``, oldest first."""
        original = question.strip()
        lines = self._lines(history)
        if not lines or not original:
            return RewrittenQuestion(question=original, original=original)

        messages = [
            LLMMessage("system", render_prompt("rewrite")),
            LLMMessage("user", render_prompt("rewrite_input", history=lines, question=original)),
        ]
        try:
            with log_step("chat.rewrite", history=len(lines)):
                result = await self._llm.complete_json(
                    messages, StandaloneQuestion, temperature=0.0, usage=usage
                )
        except LLM_ERRORS as exc:
            log.warning("chat.rewrite_failed", error=type(exc).__name__)
            return RewrittenQuestion(question=original, original=original)

        standalone = " ".join(result.question.split())
        if not standalone or len(standalone) > len(original) + MAX_GROWTH:
            log.warning("chat.rewrite_discarded", chars=len(standalone))
            return RewrittenQuestion(question=original, original=original)
        changed = standalone != " ".join(original.split())
        return RewrittenQuestion(question=standalone, original=original, rewritten=changed)

    def _lines(self, history: Sequence[Message]) -> list[_Line]:
        """The last ``history_messages`` user/assistant messages, long ones cut."""
        if self._history_messages == 0:
            return []
        turns = [m for m in history if m.role in _SPEAKERS and m.content.strip()]
        return [
            _Line(_SPEAKERS[m.role], _cut(" ".join(m.content.split())))
            for m in turns[-self._history_messages :]
        ]


def _cut(text: str) -> str:
    return text if len(text) <= MAX_HISTORY_CHARS else text[: MAX_HISTORY_CHARS - 1] + "…"
