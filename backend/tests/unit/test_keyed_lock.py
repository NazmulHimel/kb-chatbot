import asyncio

from kbbot.core.concurrency import KeyedLock


async def test_same_key_runs_one_at_a_time_and_other_keys_in_parallel() -> None:
    locks = KeyedLock()
    running: dict[str, int] = {"a": 0, "b": 0}
    peak: dict[str, int] = {"a": 0, "b": 0}
    both_keys_at_once = False

    async def work(key: str) -> None:
        nonlocal both_keys_at_once
        async with locks(key):
            running[key] += 1
            peak[key] = max(peak[key], running[key])
            both_keys_at_once |= running["a"] > 0 and running["b"] > 0
            await asyncio.sleep(0.01)
            running[key] -= 1

    await asyncio.gather(*(work(k) for k in "aabbab"))
    assert peak == {"a": 1, "b": 1}
    assert both_keys_at_once
    assert locks.busy_keys == 0  # entries are dropped when unused
    assert locks  # an idle lock table is still truthy (``locks or KeyedLock()`` keeps it)


async def test_cancelled_waiter_releases_its_entry() -> None:
    locks = KeyedLock()
    holding = asyncio.Event()
    release = asyncio.Event()

    async def holder() -> None:
        async with locks("k"):
            holding.set()
            await release.wait()

    async def waiter() -> None:
        async with locks("k"):
            raise AssertionError("never acquired")

    held = asyncio.create_task(holder())
    await holding.wait()
    waiting = asyncio.create_task(waiter())
    await asyncio.sleep(0)
    waiting.cancel()
    await asyncio.gather(waiting, return_exceptions=True)
    release.set()
    await held
    assert locks.busy_keys == 0
