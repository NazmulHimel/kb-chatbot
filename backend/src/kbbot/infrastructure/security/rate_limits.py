"""Rate limits counted in this process's memory, with the ``limits`` library.

Moving windows: "20/minute" allows 20 requests in any 60 seconds, not 20 per clock minute,
so there is no burst of 40 around a minute's end. The counters are lost on a restart and not
shared between processes, which is fine for one backend process (design decision 6).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping

import limits
from limits.storage import MemoryStorage
from limits.strategies import MovingWindowRateLimiter

from kbbot.core.errors import RateLimited

TOO_MANY = "Too many requests. Please wait a moment and try again."


class MemoryRateLimiter:
    """``RateLimiterPort`` for the rules it is given, such as ``{"chat": "20/minute"}``."""

    def __init__(self, rules: Mapping[str, str], *, clock: Callable[[], float] = time.time) -> None:
        self._rules = {name: limits.parse(limit) for name, limit in rules.items()}
        self._limiter = MovingWindowRateLimiter(MemoryStorage())
        self._clock = clock

    def hit(self, rule: str, key: str) -> None:
        item = self._rules[rule]  # a KeyError is a programming error: an unknown rule
        if self._limiter.hit(item, rule, key):
            return
        reset_at, _ = self._limiter.get_window_stats(item, rule, key)
        raise RateLimited(TOO_MANY, retry_after=max(1, math.ceil(reset_at - self._clock())))
