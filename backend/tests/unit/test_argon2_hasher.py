"""The argon2id password hasher (real argon2, a few hashes only: each takes ~50 ms)."""

import threading
import time

import anyio
from argon2 import PasswordHasher

from kbbot.infrastructure.security.argon2_hasher import Argon2PasswordHasher

PASSWORD = "correct horse battery"


async def test_hash_and_verify() -> None:
    hasher = Argon2PasswordHasher()

    first = await hasher.hash(PASSWORD)
    second = await hasher.hash(PASSWORD)

    assert first.startswith("$argon2id$")
    assert PASSWORD not in first
    assert first != second  # each hash has its own salt
    assert await hasher.verify(first, PASSWORD)
    assert not await hasher.verify(first, PASSWORD + "!")
    assert not hasher.needs_rehash(first)


async def test_damaged_or_foreign_hash_never_matches() -> None:
    hasher = Argon2PasswordHasher()
    for stored in ("", "plain text", "$2b$12$abcdefghijklmnopqrstuv", "hashed:" + PASSWORD):
        assert not await hasher.verify(stored, PASSWORD)
        assert hasher.needs_rehash(stored)


async def test_weaker_old_hash_needs_rehash() -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1)
    old = weak.hash(PASSWORD)
    hasher = Argon2PasswordHasher()

    assert await hasher.verify(old, PASSWORD)  # still lets the user in
    assert hasher.needs_rehash(old)


class SlowHasher(PasswordHasher):
    """Records how many hashes and checks run at the same moment, and on which threads."""

    def __init__(self) -> None:
        super().__init__()
        self.lock = threading.Lock()
        self.running = 0
        self.most = 0
        self.threads: set[int] = set()

    def _work(self) -> None:
        with self.lock:
            self.running += 1
            self.most = max(self.most, self.running)
            self.threads.add(threading.get_ident())
        time.sleep(0.05)
        with self.lock:
            self.running -= 1

    def hash(self, password: str | bytes, *, salt: bytes | None = None) -> str:
        self._work()
        return "done"

    def verify(self, hash: str | bytes, password: str | bytes) -> bool:
        self._work()
        return True


async def test_hashes_and_checks_run_in_worker_threads_two_at_a_time() -> None:
    slow = SlowHasher()
    hasher = Argon2PasswordHasher(slow, max_parallel=2)

    async with anyio.create_task_group() as tasks:
        for _ in range(3):
            tasks.start_soon(hasher.hash, PASSWORD)
            tasks.start_soon(hasher.verify, "done", PASSWORD)

    assert slow.most == 2
    assert slow.threads
    assert threading.get_ident() not in slow.threads  # never on the event loop's thread
