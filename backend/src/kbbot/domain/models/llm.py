"""Value objects exchanged with language models."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

LLMRole = Literal["system", "user", "assistant"]


@dataclass(frozen=True, slots=True)
class LLMMessage:
    """One message of a chat-completion prompt."""

    role: LLMRole
    content: str


@dataclass(frozen=True, slots=True, kw_only=True)
class TokenUsage:
    """Tokens spent by one model call."""

    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        """Prompt plus completion tokens."""
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True, slots=True, kw_only=True)
class LLMResult:
    """A complete (non-streamed) model answer."""

    text: str
    model: str
    usage: TokenUsage = TokenUsage()


@dataclass(slots=True)
class UsageCollector:
    """Adds up the tokens of several model calls (one chat turn). Mutable on purpose: calls
    that return only their content (streams, structured output) report their usage here."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0

    def add(self, usage: TokenUsage) -> None:
        self.prompt_tokens += usage.prompt_tokens
        self.completion_tokens += usage.completion_tokens
        self.calls += 1
