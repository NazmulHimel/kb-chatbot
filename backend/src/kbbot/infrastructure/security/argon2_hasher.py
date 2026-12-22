"""``PasswordHasherPort`` with argon2id (argon2-cffi)."""

from __future__ import annotations

import anyio
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError


class Argon2PasswordHasher:
    """argon2id with argon2-cffi's defaults: RFC 9106's low-memory profile (64 MiB, 3 passes).

    Hashing takes tens of milliseconds and 64 MiB, so it runs in a worker thread, and at most
    ``max_parallel`` at a time: a burst of logins must not use up the memory or every thread.
    """

    def __init__(self, hasher: PasswordHasher | None = None, *, max_parallel: int = 2) -> None:
        self._hasher = hasher or PasswordHasher()
        self._max_parallel = max_parallel
        self._limiter: anyio.CapacityLimiter | None = None

    def _slots(self) -> anyio.CapacityLimiter:
        # Made on first use, inside the event loop that will use it.
        if self._limiter is None:
            self._limiter = anyio.CapacityLimiter(self._max_parallel)
        return self._limiter

    async def hash(self, password: str) -> str:
        return await anyio.to_thread.run_sync(self._hasher.hash, password, limiter=self._slots())

    async def verify(self, password_hash: str, password: str) -> bool:
        return await anyio.to_thread.run_sync(
            self._verify, password_hash, password, limiter=self._slots()
        )

    def _verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(password_hash, password)
        except (VerificationError, InvalidHashError):  # wrong password, or not an argon2 hash
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        try:
            return self._hasher.check_needs_rehash(password_hash)
        except InvalidHashError:
            return True
