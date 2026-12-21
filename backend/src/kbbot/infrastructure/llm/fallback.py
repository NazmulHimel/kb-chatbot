"""LLMPort that falls back to a secondary model when the primary is rate-limited or down."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence

import structlog

from kbbot.core.errors import LLMUnavailable, RateLimited
from kbbot.domain.models import LLMMessage, LLMResult, UsageCollector
from kbbot.domain.ports import LLMPort, StructuredT

_SWITCH_ON = (RateLimited, LLMUnavailable)

log = structlog.get_logger(__name__)


class FallbackLLM:
    """Try ``primary`` (e.g. Groq); on rate limit or outage use ``secondary`` (e.g. Ollama)."""

    def __init__(self, primary: LLMPort, secondary: LLMPort) -> None:
        self._primary = primary
        self._secondary = secondary

    @property
    def model_name(self) -> str:
        return self._primary.model_name

    def _switching(self, exc: Exception) -> None:
        log.warning(
            "llm.fallback",
            reason=type(exc).__name__,
            primary=self._primary.model_name,
            secondary=self._secondary.model_name,
        )

    async def complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        try:
            return await self._primary.complete(
                messages, temperature=temperature, max_tokens=max_tokens
            )
        except _SWITCH_ON as exc:
            self._switching(exc)
            return await self._secondary.complete(
                messages, temperature=temperature, max_tokens=max_tokens
            )

    async def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        usage: UsageCollector | None = None,
    ) -> AsyncIterator[str]:
        started = False
        try:
            async for token in self._primary.stream(
                messages, temperature=temperature, max_tokens=max_tokens, usage=usage
            ):
                started = True
                yield token
        except _SWITCH_ON as exc:
            if started:  # tokens already reached the user: switching would garble the answer
                raise
            self._switching(exc)
            async for token in self._secondary.stream(
                messages, temperature=temperature, max_tokens=max_tokens, usage=usage
            ):
                yield token

    async def complete_json(
        self,
        messages: Sequence[LLMMessage],
        schema: type[StructuredT],
        *,
        temperature: float | None = None,
        usage: UsageCollector | None = None,
    ) -> StructuredT:
        try:
            return await self._primary.complete_json(
                messages, schema, temperature=temperature, usage=usage
            )
        except _SWITCH_ON as exc:
            self._switching(exc)
            return await self._secondary.complete_json(
                messages, schema, temperature=temperature, usage=usage
            )
