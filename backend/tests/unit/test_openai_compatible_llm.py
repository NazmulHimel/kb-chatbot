"""LLM adapter tests against a mocked OpenAI-compatible HTTP API (respx)."""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import respx
import structlog
from pydantic import BaseModel

from kbbot.core.errors import LLMOutputInvalid, LLMUnavailable, RateLimited
from kbbot.domain.models import LLMMessage, UsageCollector
from kbbot.infrastructure.llm.openai_compatible import OpenAICompatibleLLM

BASE = "https://llm.test/openai/v1"
URL = f"{BASE}/chat/completions"
PROMPT = [LLMMessage("user", "Where is my order?")]


class Decision(BaseModel):
    route: str
    language: str


def completion(
    content: str, *, prompt_tokens: int = 11, completion_tokens: int = 7
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": "llama-test",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def sse(*tokens: str, usage: tuple[int, int] | None = None, finish: str | None = None) -> bytes:
    events = []
    for token in tokens:
        chunk = {
            "id": "chatcmpl-1",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "llama-test",
            "choices": [{"index": 0, "delta": {"content": token}, "finish_reason": finish}],
        }
        events.append(f"data: {json.dumps(chunk)}\n\n")
    if usage:  # the last chunk of a stream with include_usage: no choices
        counts = {"prompt_tokens": usage[0], "completion_tokens": usage[1], "total_tokens": 0}
        last = {"id": "1", "object": "chat.completion.chunk", "created": 1, "model": "m"}
        events.append(f"data: {json.dumps({**last, 'choices': [], 'usage': counts})}\n\n")
    events.append("data: [DONE]\n\n")
    return "".join(events).encode()


@pytest.fixture
def llm() -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        provider="groq",
        model="llama-test",
        base_url=BASE,
        api_key="test-key",
        timeout=5,
        max_retries=2,
        backoff_seconds=0,
    )


@respx.mock
async def test_complete_returns_text_and_usage(llm: OpenAICompatibleLLM) -> None:
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=completion("Hello")))

    result = await llm.complete(PROMPT, temperature=0.3, max_tokens=50)

    assert result.text == "Hello"
    assert result.model == "llama-test"
    assert result.usage.total_tokens == 18
    sent = json.loads(route.calls.last.request.content)
    assert sent["model"] == "llama-test"
    assert sent["temperature"] == 0.3
    assert sent["max_tokens"] == 50
    assert sent["messages"] == [{"role": "user", "content": "Where is my order?"}]
    assert route.calls.last.request.headers["authorization"] == "Bearer test-key"


@respx.mock
async def test_retries_on_429_then_succeeds(llm: OpenAICompatibleLLM) -> None:
    route = respx.post(URL).mock(
        side_effect=[
            httpx.Response(429, json={"error": {"message": "slow down"}}),
            httpx.Response(503, json={"error": {"message": "busy"}}),
            httpx.Response(200, json=completion("ok")),
        ]
    )
    assert (await llm.complete(PROMPT)).text == "ok"
    assert route.call_count == 3


@respx.mock
async def test_rate_limit_exhausted_maps_to_rate_limited(llm: OpenAICompatibleLLM) -> None:
    route = respx.post(URL).mock(return_value=httpx.Response(429, json={"error": {}}))
    with pytest.raises(RateLimited):
        await llm.complete(PROMPT)
    assert route.call_count == 3  # 1 try + 2 retries


@respx.mock
async def test_server_error_exhausted_maps_to_unavailable(llm: OpenAICompatibleLLM) -> None:
    respx.post(URL).mock(return_value=httpx.Response(500, json={"error": {}}))
    with pytest.raises(LLMUnavailable, match="HTTP 500"):
        await llm.complete(PROMPT)


@respx.mock
async def test_auth_error_is_not_retried(llm: OpenAICompatibleLLM) -> None:
    route = respx.post(URL).mock(return_value=httpx.Response(401, json={"error": {}}))
    with pytest.raises(LLMUnavailable, match="HTTP 401"):
        await llm.complete(PROMPT)
    assert route.call_count == 1


@respx.mock
async def test_timeouts_are_retried_then_unavailable(llm: OpenAICompatibleLLM) -> None:
    route = respx.post(URL).mock(side_effect=httpx.ReadTimeout("timed out"))
    with pytest.raises(LLMUnavailable, match="unreachable"):
        await llm.complete(PROMPT)
    assert route.call_count == 3


@respx.mock
async def test_stream_yields_tokens(llm: OpenAICompatibleLLM) -> None:
    route = respx.post(URL).mock(
        return_value=httpx.Response(
            200,
            content=sse("Your ", "order ", "ships today."),
            headers={"content-type": "text/event-stream"},
        )
    )
    tokens = [t async for t in llm.stream(PROMPT)]

    assert tokens == ["Your ", "order ", "ships today."]
    assert json.loads(route.calls.last.request.content)["stream"] is True


@respx.mock
@pytest.mark.parametrize(("finish", "cut_off"), [("length", True), ("stop", False)])
async def test_an_answer_cut_off_by_the_token_limit_is_logged(
    llm: OpenAICompatibleLLM, finish: str, cut_off: bool
) -> None:
    respx.post(URL).mock(
        return_value=httpx.Response(
            200, content=sse("1, 2,", finish=finish), headers={"content-type": "text/event-stream"}
        )
    )
    with structlog.testing.capture_logs() as logs:
        assert [t async for t in llm.stream(PROMPT, max_tokens=5)] == ["1, 2,"]
    assert any(entry["event"] == "llm.answer_cut_off" for entry in logs) is cut_off


class BrokenBody(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield sse("Your ").removesuffix(b"data: [DONE]\n\n")
        raise httpx.ReadError("connection reset")


@respx.mock
async def test_a_connection_lost_while_streaming_is_unavailable(llm: OpenAICompatibleLLM) -> None:
    respx.post(URL).mock(
        return_value=httpx.Response(
            200, stream=BrokenBody(), headers={"content-type": "text/event-stream"}
        )
    )
    stream = aiter(llm.stream(PROMPT))
    assert await anext(stream) == "Your "
    with pytest.raises(LLMUnavailable):
        await anext(stream)


@respx.mock
async def test_usage_of_streams_and_structured_calls_is_collected(
    llm: OpenAICompatibleLLM,
) -> None:
    route = respx.post(URL).mock(
        side_effect=[
            httpx.Response(
                200,
                content=sse("hi", usage=(20, 3)),
                headers={"content-type": "text/event-stream"},
            ),
            httpx.Response(200, json=completion("not json")),  # repaired: both calls count
            httpx.Response(200, json=completion('{"route": "sql", "language": "bn"}')),
        ]
    )
    usage = UsageCollector()
    assert [t async for t in llm.stream(PROMPT, usage=usage)] == ["hi"]
    sent = json.loads(route.calls.last.request.content)
    assert sent["stream_options"] == {"include_usage": True}
    assert (usage.prompt_tokens, usage.completion_tokens, usage.calls) == (20, 3, 1)

    await llm.complete_json(PROMPT, Decision, usage=usage)
    assert (usage.prompt_tokens, usage.completion_tokens, usage.calls) == (42, 17, 3)


@respx.mock
async def test_stream_open_is_retried(llm: OpenAICompatibleLLM) -> None:
    respx.post(URL).mock(
        side_effect=[
            httpx.Response(429, json={"error": {}}),
            httpx.Response(200, content=sse("hi"), headers={"content-type": "text/event-stream"}),
        ]
    )
    assert [t async for t in llm.stream(PROMPT)] == ["hi"]


@respx.mock
async def test_complete_json_valid(llm: OpenAICompatibleLLM) -> None:
    route = respx.post(URL).mock(
        return_value=httpx.Response(200, json=completion('{"route": "sql", "language": "bn"}'))
    )
    decision = await llm.complete_json(PROMPT, Decision)

    assert decision == Decision(route="sql", language="bn")
    sent = json.loads(route.calls.last.request.content)
    assert sent["response_format"] == {"type": "json_object"}
    assert sent["messages"][0]["role"] == "system"
    assert '"route"' in sent["messages"][0]["content"]  # JSON schema is in the prompt


@respx.mock
async def test_complete_json_strips_code_fences(llm: OpenAICompatibleLLM) -> None:
    fenced = '```json\n{"route": "rag", "language": "en"}\n```'
    respx.post(URL).mock(return_value=httpx.Response(200, json=completion(fenced)))
    assert (await llm.complete_json(PROMPT, Decision)).route == "rag"


@respx.mock
async def test_complete_json_retries_once_with_validation_error(llm: OpenAICompatibleLLM) -> None:
    route = respx.post(URL).mock(
        side_effect=[
            httpx.Response(200, json=completion('{"route": "sql"}')),
            httpx.Response(200, json=completion('{"route": "sql", "language": "en"}')),
        ]
    )
    decision = await llm.complete_json(PROMPT, Decision)

    assert decision.language == "en"
    assert route.call_count == 2
    retry_messages = json.loads(route.calls.last.request.content)["messages"]
    assert retry_messages[-2] == {"role": "assistant", "content": '{"route": "sql"}'}
    assert "language" in retry_messages[-1]["content"]  # the validation error is sent back


def json_mode_failure() -> httpx.Response:
    """What Groq answers when the model's output is not valid JSON in JSON mode."""
    error = {
        "message": "Failed to generate JSON. Please adjust your prompt.",
        "type": "invalid_request_error",
        "code": "json_validate_failed",
        "failed_generation": "Sure! Here it is",
    }
    return httpx.Response(400, json={"error": error})


@respx.mock
async def test_json_mode_failures_are_retried_once(llm: OpenAICompatibleLLM) -> None:
    valid = httpx.Response(200, json=completion('{"route": "sql", "language": "en"}'))
    route = respx.post(URL).mock(side_effect=[json_mode_failure(), valid])
    assert (await llm.complete_json(PROMPT, Decision)).route == "sql"
    assert route.call_count == 2

    route = respx.post(URL).mock(side_effect=[json_mode_failure(), json_mode_failure()])
    with pytest.raises(LLMOutputInvalid):  # not "unavailable": the provider is fine
        await llm.complete_json(PROMPT, Decision)


@respx.mock
async def test_complete_json_gives_up_after_one_retry(llm: OpenAICompatibleLLM) -> None:
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=completion("not json")))
    with pytest.raises(LLMOutputInvalid):
        await llm.complete_json(PROMPT, Decision)
    assert route.call_count == 2
