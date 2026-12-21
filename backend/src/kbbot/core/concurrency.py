"""Small asyncio helpers shared by the layers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Hashable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field

import anyio


@dataclass(slots=True)
class _Entry:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: int = 0


class KeyedLock:
    """One :class:`asyncio.Lock` per key; a key's lock is dropped once nobody holds or awaits it.

    Serialises work on the same item (e.g. one document) while different items run in
    parallel. It only guards one process: run a single worker per database.
    """

    def __init__(self) -> None:
        self._entries: dict[Hashable, _Entry] = {}

    @asynccontextmanager
    async def __call__(self, key: Hashable) -> AsyncIterator[None]:
        entry = self._entries.get(key)
        if entry is None:
            entry = self._entries[key] = _Entry()
        entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            entry.users -= 1
            if entry.users == 0:
                del self._entries[key]

    @property
    def busy_keys(self) -> int:
        """Number of keys currently held or awaited.

        Deliberately not ``__len__``: that would make an idle lock table falsy, and
        ``locks or KeyedLock()`` would then silently replace a shared instance.
        """
        return len(self._entries)


@contextmanager
def finish_despite_disconnect() -> Iterator[None]:
    """Let the block finish although the request it belongs to was cancelled.

    When a client disconnects, the server (anyio) cancels every ``await`` of its request again
    and again, so without this nothing could be saved any more.
    """
    with anyio.CancelScope(shield=True):
        yield
