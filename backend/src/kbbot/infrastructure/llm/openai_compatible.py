"""LLMPort for any OpenAI-compatible chat API (Groq, Ollama, ...) via the openai SDK."""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any, TypeVar

import httpx
import openai
import structlog
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam
from pydantic import ValidationError
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from kbbot.core.errors import LLMOutputInvalid, LLMUnavailable, RateLimited
from kbbot.domain.models import LLMMessage, LLMResult, TokenUsage, UsageCollector
from kbbot.domain.ports import StructuredT
from kbbot.prompts import render_prompt

T = TypeVar("T")

# Retried with backoff: rate limits, server errors, timeouts and connection drops.
RETRYABLE: tuple[type[Exception], ...] = (
    openai.RateLimitError,
    openai.InternalServerError,
    openai.APIConnectionError,  # includes APITimeoutError
)
# Groq answers HTTP 400 with this code when the model's output is not JSON in JSON mode.
JSON_MODE_FAILED = "json_validate_failed"
_FENCE = re.compile(r"^\s*```(?:json)?\s*(?P<body>.*?)\s*```\s*$", re.DOTALL)

log = structlog.get_logger(__name__)


def _to_params(messages: Sequence[LLMMessage]) -> list[ChatCompletionMessageParam]:
    params: list[ChatCompletionMessageParam] = []
    for message in messages:
        if message.role == "system":
            params.append({"role": "system", "content": message.content})
        elif message.role == "assistant":
            params.append({"role": "assistant", "content": message.content})
        else:
            params.append({"role": "user", "content": message.content})
    return params


def _strip_fences(text: str) -> str:
    match = _FENCE.match(text)
    return match["body"] if match else text.strip()


class OpenAICompatibleLLM:
    """One adapter for Groq and Ollama: same protocol, different ``base_url``."""

    def __init__(
        self,
        *,
        provider: str,
        model: str,
        base_url: str,
        api_key: str | None,
        timeout: float = 30.0,
        max_retries: int = 3,
        temperature: float = 0.1,
        backoff_seconds: float = 0.5,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self.provider = provider
        self._model = model
        self._temperature = temperature
        self._attempts = max_retries + 1
        self._backoff = backoff_seconds
        # Retries are handled here (tenacity), so the SDK's own retries are off.
        self._client = client or AsyncOpenAI(
            base_url=base_url,
            api_key=api_key or "not-set",
            timeout=timeout,
            max_retries=0,
        )

    @property
    def model_name(self) -> str:
        return self._model

    # ------------------------------------------------------------------ helpers

    async def _call(self, operation: Callable[[], Awaitable[T]]) -> T:
        """Run ``operation`` with retries and map provider errors to domain errors."""
        try:
            async for attempt in AsyncRetrying(
                retry=retry_if_exception_type(RETRYABLE),
                stop=stop_after_attempt(self._attempts),
                wait=wait_exponential(multiplier=self._backoff, max=20),
                reraise=True,
            ):
                with attempt:
                    return await operation()
        except openai.RateLimitError as exc:
            raise RateLimited(f"{self.provider} rate limit reached") from exc
        except openai.APIStatusError as exc:
            if exc.code == JSON_MODE_FAILED:
                raise LLMOutputInvalid(f"{self.provider} got no valid JSON from the model") from exc
            raise LLMUnavailable(f"{self.provider} returned HTTP {exc.status_code}") from exc
        except openai.APIConnectionError as exc:
            raise LLMUnavailable(f"{self.provider} is unreachable: {type(exc).__name__}") from exc
        raise AssertionError("unreachable")  # pragma: no cover

    def _log_usage(self, usage: TokenUsage, started: float, *, kind: str) -> None:
        log.info(
            "llm.call",
            provider=self.provider,
            model=self._model,
            kind=kind,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )

    # ------------------------------------------------------------------ LLMPort

    async def complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        return await self._complete(messages, temperature=temperature, max_tokens=max_tokens)

    async def _complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResult:
        started = time.perf_counter()
        extra: dict[str, Any] = {"response_format": {"type": "json_object"}} if json_mode else {}
        response = await self._call(
            lambda: self._client.chat.completions.create(
                model=self._model,
                messages=_to_params(messages),
                temperature=self._temperature if temperature is None else temperature,
                max_tokens=max_tokens,
                **extra,
            )
        )
        usage = TokenUsage(
            prompt_tokens=response.usage.prompt_tokens if response.usage else 0,
            completion_tokens=response.usage.completion_tokens if response.usage else 0,
        )
        self._log_usage(usage, started, kind="json" if json_mode else "complete")
        text = response.choices[0].message.content if response.choices else None
        return LLMResult(text=text or "", model=response.model or self._model, usage=usage)

    async def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        usage: UsageCollector | None = None,
    ) -> AsyncIterator[str]:
        started = time.perf_counter()
        # Only opening the stream is retried; a stream that breaks mid-way raises.
        stream = await self._call(
            lambda: self._client.chat.completions.create(
                model=self._model,
                messages=_to_params(messages),
                temperature=self._temperature if temperature is None else temperature,
                max_tokens=max_tokens,
                stream=True,
                stream_options={"include_usage": True},  # sent in a last, empty chunk
            )
        )
        spent = TokenUsage()
        try:
            async for chunk in stream:
                if chunk.usage:
                    spent = TokenUsage(
                        prompt_tokens=chunk.usage.prompt_tokens,
                        completion_tokens=chunk.usage.completion_tokens,
                    )
                if not chunk.choices:
                    continue
                if chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content
                if chunk.choices[0].finish_reason == "length":  # reasoning tokens count too
                    log.warning("llm.answer_cut_off", model=self._model, max_tokens=max_tokens)
        except (openai.APIError, httpx.HTTPError) as exc:  # the SDK does not wrap read errors
            raise LLMUnavailable(f"{self.provider} stream failed") from exc
        self._log_usage(spent, started, kind="stream")
        if usage is not None:
            usage.add(spent)

    async def complete_json(
        self,
        messages: Sequence[LLMMessage],
        schema: type[StructuredT],
        *,
        temperature: float | None = None,
        usage: UsageCollector | None = None,
    ) -> StructuredT:
        instruction = render_prompt(
            "json_output", schema=json.dumps(schema.model_json_schema(), ensure_ascii=False)
        )
        conversation = [LLMMessage("system", instruction), *messages]
        try:
            result = await self._complete(conversation, temperature=temperature, json_mode=True)
            if usage is not None:
                usage.add(result.usage)
            return schema.model_validate_json(_strip_fences(result.text))
        except LLMOutputInvalid:  # rejected by the provider: there is no output to repair
            log.warning("llm.json_rejected", model=self._model)
        except ValidationError as first_error:
            log.warning("llm.json_invalid", model=self._model, errors=first_error.error_count())
            repair = render_prompt("json_repair", errors=str(first_error))
            conversation += [LLMMessage("assistant", result.text), LLMMessage("user", repair)]
        retry = await self._complete(conversation, temperature=temperature, json_mode=True)
        if usage is not None:
            usage.add(retry.usage)
        try:
            return schema.model_validate_json(_strip_fences(retry.text))
        except ValidationError as exc:
            raise LLMOutputInvalid(f"{self.provider} returned invalid {schema.__name__}") from exc
