"""Keep to a provider's rate limits, and know when a limit or an outage spoiled an answer.

Groq's free tier allows a number of tokens per minute and of requests per day, and says in
every response what is left. :class:`PacedTransport` waits before a request that would not
fit, and repeats one refused for a moment. It adds up the time it waited, so that the bot's
answer times can be reported without it. If the limit lasts longer (the daily one), it gives
up and says so in ``blocked_for``.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

import httpx
import openai
from openai import AsyncOpenAI

from kbbot.core.config import LLMSettings
from kbbot.core.errors import LLMUnavailable, RateLimited
from kbbot.infrastructure.llm.openai_compatible import OpenAICompatibleLLM

T = TypeVar("T")

MAX_WAIT_S = 120.0
#: Room for the answer (with the model's reasoning) on top of the prompt.
ANSWER_TOKENS = 1000
BYTES_PER_TOKEN = 3.5
UNKNOWN_WAIT_S = 20.0
#: Refusals of this one request: the question fails, but the provider works.
_REQUEST_REFUSED = frozenset({400, 413, 422})


class PacedTransport(httpx.AsyncBaseTransport):
    """An httpx transport that waits for the provider's limits. For calls one after another."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport | None = None,
        *,
        max_wait_s: float = MAX_WAIT_S,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._inner = inner or httpx.AsyncHTTPTransport()
        self._max_wait = max_wait_s
        self._sleep = sleep
        self._clock = clock
        self.token_limit: float | None = None  # per minute
        self._tokens_left = 0.0
        self._seen_at = 0.0
        self.waited_s = 0.0
        self.requests = 0  # that were answered: refused ones cost nothing
        self.requests_left: int | None = None
        self.requests_limit: int | None = None
        #: Seconds until the provider takes requests again, if that is too long to wait for.
        self.blocked_for: float | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        while True:
            await self._make_room(len(body) / BYTES_PER_TOKEN + ANSWER_TOKENS)
            started = self._clock()
            response = await self._inner.handle_async_request(request)
            self._note(response.headers)
            if response.status_code != httpx.codes.TOO_MANY_REQUESTS:
                self.requests += 1
                self.blocked_for = None
                return response
            wait = _number(response.headers.get("retry-after")) or UNKNOWN_WAIT_S
            if wait > self._max_wait:
                self.blocked_for = wait
                return response
            await response.aclose()
            self.waited_s += self._clock() - started  # the refused attempt itself
            await self._wait(wait + 0.5)

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def _make_room(self, tokens: float) -> None:
        """Wait until the minute's allowance, which refills steadily, has ``tokens`` left."""
        if not self.token_limit:
            return
        per_second = self.token_limit / 60
        left = self._tokens_left + (self._clock() - self._seen_at) * per_second
        missing = min(tokens, self.token_limit) - min(left, self.token_limit)
        if missing > 0:
            await self._wait(missing / per_second)

    async def _wait(self, seconds: float) -> None:
        await self._sleep(seconds)
        self.waited_s += seconds

    def _note(self, headers: httpx.Headers) -> None:
        limit = _number(headers.get("x-ratelimit-limit-tokens"))
        left = _number(headers.get("x-ratelimit-remaining-tokens"))
        if limit and left is not None:
            self.token_limit, self._tokens_left, self._seen_at = limit, left, self._clock()
        requests_limit = _number(headers.get("x-ratelimit-limit-requests"))
        requests_left = _number(headers.get("x-ratelimit-remaining-requests"))
        if requests_limit and requests_left is not None:
            self.requests_limit, self.requests_left = int(requests_limit), int(requests_left)


def _number(value: str | None) -> float | None:
    return float(value) if value and re.fullmatch(r"\d+(\.\d+)?", value) else None


class PacedLLM(OpenAICompatibleLLM):
    """The app's own adapter over a :class:`PacedTransport`.

    ``outage`` holds the error if the provider did not answer. The chat pipeline hides some of
    these: without an answer from the router, for example, it just searches the documents. Such
    an answer says nothing about the bot and must not be graded.
    """

    def __init__(
        self, settings: LLMSettings, *, model: str | None = None, transport: PacedTransport
    ) -> None:
        key = settings.api_key.get_secret_value() if settings.api_key else "not-set"
        super().__init__(
            provider=settings.provider,
            model=model or settings.model,
            base_url=settings.base_url,
            api_key=key,
            max_retries=settings.max_retries,
            temperature=settings.temperature,
            client=AsyncOpenAI(
                base_url=settings.base_url,
                api_key=key,
                max_retries=0,
                timeout=settings.timeout,
                http_client=httpx.AsyncClient(transport=transport, timeout=settings.timeout),
            ),
        )
        self.transport = transport
        self.outage: LLMUnavailable | RateLimited | None = None
        self.refused = False  # one request was not acceptable, for example too long

    def reset(self) -> None:
        self.outage, self.refused = None, False

    async def aclose(self) -> None:
        await self._client.close()

    async def _call(self, operation: Callable[[], Awaitable[T]]) -> T:
        try:
            return await super()._call(operation)
        except (LLMUnavailable, RateLimited) as exc:
            cause = exc.__cause__
            if isinstance(cause, openai.APIStatusError) and cause.status_code in _REQUEST_REFUSED:
                self.refused = True
            else:
                self.outage = exc
            raise
