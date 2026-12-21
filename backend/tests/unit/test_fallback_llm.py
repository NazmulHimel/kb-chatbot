from collections.abc import AsyncIterator, Sequence

import pytest
from pydantic import BaseModel

from kbbot.core.errors import LLMUnavailable, RateLimited, ValidationFailed
from kbbot.domain.models import LLMMessage, LLMResult, UsageCollector
from kbbot.domain.ports import StructuredT
from kbbot.infrastructure.llm.fallback import FallbackLLM
from tests.fakes import FakeLLM

PROMPT = [LLMMessage("user", "hi")]


class Answer(BaseModel):
    value: str


class FailingLLM:
    """Raises ``error`` on every call, optionally after streaming some tokens."""

    def __init__(self, error: Exception, tokens_before_failure: Sequence[str] = ()) -> None:
        self.error = error
        self.tokens = list(tokens_before_failure)

    @property
    def model_name(self) -> str:
        return "failing"

    async def complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        raise self.error

    async def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        usage: UsageCollector | None = None,
    ) -> AsyncIterator[str]:
        for token in self.tokens:
            yield token
        raise self.error

    async def complete_json(
        self,
        messages: Sequence[LLMMessage],
        schema: type[StructuredT],
        *,
        temperature: float | None = None,
        usage: UsageCollector | None = None,
    ) -> StructuredT:
        raise self.error


async def test_primary_used_when_healthy() -> None:
    primary, secondary = FakeLLM(["from primary"]), FakeLLM(["from secondary"])
    llm = FallbackLLM(primary, secondary)

    assert (await llm.complete(PROMPT)).text == "from primary"
    assert secondary.calls == []
    assert llm.model_name == "fake-llm"


@pytest.mark.parametrize("error", [RateLimited("429"), LLMUnavailable("down")])
async def test_switches_on_rate_limit_or_outage(error: Exception) -> None:
    secondary = FakeLLM(["backup", '{"value": "json"}', "streamed answer"])
    llm = FallbackLLM(FailingLLM(error), secondary)

    assert (await llm.complete(PROMPT)).text == "backup"
    assert (await llm.complete_json(PROMPT, Answer)).value == "json"
    assert "".join([t async for t in llm.stream(PROMPT)]) == "streamed answer"


async def test_other_errors_are_not_swallowed() -> None:
    llm = FallbackLLM(FailingLLM(ValidationFailed("bad prompt")), FakeLLM(["unused"]))
    with pytest.raises(ValidationFailed):
        await llm.complete(PROMPT)


async def test_no_switch_after_stream_started() -> None:
    secondary = FakeLLM(["unused"])
    llm = FallbackLLM(FailingLLM(LLMUnavailable("dropped"), ["partial "]), secondary)

    received: list[str] = []

    async def consume() -> None:
        async for token in llm.stream(PROMPT):
            received.append(token)

    with pytest.raises(LLMUnavailable):
        await consume()
    assert received == ["partial "]
    assert secondary.calls == []


async def test_usage_is_passed_to_whichever_model_answers() -> None:
    usage = UsageCollector()
    llm = FallbackLLM(FailingLLM(RateLimited("429")), FakeLLM(["hello", '{"value": "x"}']))
    assert [t async for t in llm.stream(PROMPT, usage=usage)] == ["hello"]
    await llm.complete_json(PROMPT, Answer, usage=usage)
    assert usage.calls == 2
