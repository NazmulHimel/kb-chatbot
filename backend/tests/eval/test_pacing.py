"""Waiting for the provider's limits, without a provider and without waiting."""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from kbbot.core.config import LLMSettings
from kbbot.core.errors import LLMUnavailable, RateLimited
from kbbot.domain.models import LLMMessage
from tests.eval.pacing import PacedLLM, PacedTransport

OK = {"choices": [{"message": {"role": "assistant", "content": "Hi"}, "index": 0}], "model": "m"}
HELLO = [LLMMessage("user", "Hello")]


class Time:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def limits(left: int, *, requests: int = 90) -> dict[str, str]:
    return {
        "x-ratelimit-limit-tokens": "6000",
        "x-ratelimit-remaining-tokens": str(left),
        "x-ratelimit-limit-requests": "100",
        "x-ratelimit-remaining-requests": str(requests),
    }


def paced(time: Time, handler: Callable[[httpx.Request], httpx.Response]) -> PacedLLM:
    transport = PacedTransport(
        httpx.MockTransport(handler), max_wait_s=60, sleep=time.sleep, clock=time.clock
    )
    return PacedLLM(LLMSettings(max_retries=0), transport=transport)


async def test_it_waits_until_the_tokens_are_back() -> None:
    time = Time()
    llm = paced(time, lambda _: httpx.Response(200, json=OK, headers=limits(200)))

    await llm.complete(HELLO)
    assert time.slept == []  # nothing is known about the limits yet
    await llm.complete(HELLO)
    # Needs a little over 1,000 and has 200; 100 come back per second.
    assert time.slept == [pytest.approx(8.5, abs=1)]
    assert llm.transport.waited_s == time.slept[0]
    time.now += 60
    await llm.complete(HELLO)
    assert len(time.slept) == 1  # the minute is full again
    assert (llm.transport.requests, llm.transport.requests_left) == (3, 90)


async def test_a_short_refusal_is_repeated_and_its_time_counted() -> None:
    time = Time()
    answers = [
        httpx.Response(429, headers={"retry-after": "7"}),
        httpx.Response(200, json=OK),
    ]
    llm = paced(time, lambda _: answers.pop(0))

    assert (await llm.complete(HELLO)).text == "Hi"
    assert time.slept == [7.5]
    assert llm.transport.waited_s == 7.5
    assert llm.transport.requests == 1
    assert llm.outage is None


async def test_the_daily_limit_is_an_outage() -> None:
    time = Time()
    llm = paced(time, lambda _: httpx.Response(429, headers={"retry-after": "864"}))

    with pytest.raises(RateLimited):
        await llm.complete(HELLO)
    assert time.slept == []
    assert llm.transport.blocked_for == 864
    assert isinstance(llm.outage, RateLimited)
    llm.reset()
    assert llm.outage is None


@pytest.mark.parametrize(
    ("status", "outage"), [(400, False), (413, False), (401, True), (503, True)]
)
async def test_one_refused_request_is_not_an_outage(status: int, outage: bool) -> None:
    llm = paced(Time(), lambda _: httpx.Response(status, json={"error": {"message": "no"}}))

    with pytest.raises(LLMUnavailable):
        await llm.complete(HELLO)
    assert (llm.outage is not None) is outage
    assert llm.refused is not outage


async def test_a_dead_connection_is_an_outage() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network", request=request)

    llm = paced(Time(), broken)
    with pytest.raises(LLMUnavailable):
        await llm.complete(HELLO)
    assert llm.outage is not None
