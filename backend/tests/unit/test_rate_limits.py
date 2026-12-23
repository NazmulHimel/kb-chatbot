"""The in-memory rate limiter: counts per rule and key, and says when to try again."""

import time

import pytest

from kbbot.core.errors import RateLimited
from kbbot.infrastructure.security.rate_limits import TOO_MANY, MemoryRateLimiter


def test_a_key_is_refused_after_its_limit() -> None:
    limiter = MemoryRateLimiter({"chat": "3/minute"})
    for _ in range(3):
        limiter.hit("chat", "demo:ana")
    with pytest.raises(RateLimited) as refused:
        limiter.hit("chat", "demo:ana")
    assert refused.value.message == TOO_MANY
    assert refused.value.retry_after is not None
    assert 1 <= refused.value.retry_after <= 60


def test_keys_and_rules_are_counted_apart() -> None:
    limiter = MemoryRateLimiter({"chat": "1/minute", "login": "1/minute"})
    limiter.hit("chat", "demo:ana")
    limiter.hit("chat", "demo:ben")
    limiter.hit("login", "demo:ana")  # the same key under another rule
    with pytest.raises(RateLimited):
        limiter.hit("chat", "demo:ana")


def test_retry_after_counts_from_the_oldest_hit() -> None:
    now = [time.time() + 30]  # half a minute after the hits below
    limiter = MemoryRateLimiter({"api": "2/minute"}, clock=lambda: now[0])
    limiter.hit("api", "k")
    limiter.hit("api", "k")
    with pytest.raises(RateLimited) as refused:
        limiter.hit("api", "k")
    assert refused.value.retry_after is not None
    assert 28 <= refused.value.retry_after <= 31

    now[0] += 3600  # a clock far past the window still asks for at least a second
    with pytest.raises(RateLimited) as later:
        limiter.hit("api", "k")
    assert later.value.retry_after == 1


def test_an_unknown_rule_is_a_programming_error() -> None:
    with pytest.raises(KeyError):
        MemoryRateLimiter({"chat": "1/minute"}).hit("nope", "k")


def test_a_bad_limit_fails_at_once() -> None:
    with pytest.raises(ValueError, match="couldn't parse rate limit string"):
        MemoryRateLimiter({"chat": "lots"})
