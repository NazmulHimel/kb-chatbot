"""Language model port."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Protocol, TypeVar

from pydantic import BaseModel

from kbbot.domain.models import LLMMessage, LLMResult, UsageCollector

# Pydantic is used here only as a schema/validation library for structured output;
# the domain still has no web or ORM framework imports.
StructuredT = TypeVar("StructuredT", bound=BaseModel)


class LLMPort(Protocol):
    """A chat-completion model (Groq, Ollama, ...)."""

    @property
    def model_name(self) -> str:
        """Identifier of the model that answers."""
        ...

    async def complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        """Return the full answer."""
        ...

    def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        usage: UsageCollector | None = None,
    ) -> AsyncIterator[str]:
        """Yield answer tokens as they arrive; ``usage`` is filled in when the stream ends."""
        ...

    async def complete_json(
        self,
        messages: Sequence[LLMMessage],
        schema: type[StructuredT],
        *,
        temperature: float | None = None,
        usage: UsageCollector | None = None,
    ) -> StructuredT:
        """Return the answer parsed and validated as ``schema``; tokens are added to ``usage``."""
        ...
