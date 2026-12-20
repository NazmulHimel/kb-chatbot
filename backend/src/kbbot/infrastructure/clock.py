"""The real clock."""

from __future__ import annotations

from datetime import UTC, datetime


class SystemClock:
    """``ClockPort`` over the system time, in UTC (callers convert to a local zone)."""

    def now(self) -> datetime:
        return datetime.now(UTC)
