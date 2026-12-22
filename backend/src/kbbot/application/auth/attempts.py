"""Wrong passwords per e-mail address, in memory: after a few, each try has to wait longer."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime


@dataclass(slots=True)
class _Failures:
    count: int
    last: datetime


class LoginAttempts:
    """Counts failed logins per key (the normalised e-mail; unknown addresses count too).

    The first ``free_failures`` cost nothing; then each try waits 1 s, 2 s, 4 s ... up to
    ``max_wait_seconds`` after the last failure. A success clears the count, and so do
    ``forget_after_seconds`` without a failure. Kept in memory: one backend process
    (design decision 6), and a restart forgets.
    """

    def __init__(
        self,
        *,
        free_failures: int = 5,
        max_wait_seconds: int = 900,
        forget_after_seconds: int = 3600,
        max_keys: int = 10_000,
    ) -> None:
        self._free = free_failures
        self._max_wait = max_wait_seconds
        self._forget_after = max(forget_after_seconds, max_wait_seconds)
        self._max_keys = max_keys
        self._failures: dict[str, _Failures] = {}

    def wait_seconds(self, key: str, now: datetime) -> int:
        """Whole seconds this key must still wait before the next try (0: it may try now)."""
        entry = self._current(key, now)
        if entry is None or entry.count < self._free:
            return 0
        wait = min(2 ** (entry.count - self._free), self._max_wait)
        remaining = wait - (now - entry.last).total_seconds()
        return max(0, math.ceil(remaining))

    def failed(self, key: str, now: datetime) -> None:
        entry = self._current(key, now)
        self._failures[key] = _Failures(count=(entry.count if entry else 0) + 1, last=now)
        if len(self._failures) > self._max_keys:
            self._prune(now)

    def succeeded(self, key: str) -> None:
        self._failures.pop(key, None)

    def _current(self, key: str, now: datetime) -> _Failures | None:
        entry = self._failures.get(key)
        if entry is not None and (now - entry.last).total_seconds() >= self._forget_after:
            del self._failures[key]
            return None
        return entry

    def _prune(self, now: datetime) -> None:
        for key in list(self._failures):
            self._current(key, now)
        # Still too many (a flood of made-up addresses): forget the oldest half.
        if len(self._failures) > self._max_keys:
            by_age = sorted(self._failures, key=lambda k: self._failures[k].last)
            for key in by_age[: len(by_age) // 2]:
                del self._failures[key]
