"""Wrong passwords per address: free tries, then waits that double up to a cap."""

from datetime import UTC, datetime, timedelta

from kbbot.application.auth.attempts import LoginAttempts

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)
KEY = "ana@example.com"


def fail(attempts: LoginAttempts, times: int, at: datetime = NOW, key: str = KEY) -> None:
    for _ in range(times):
        attempts.failed(key, at)


def test_the_first_failures_cost_nothing() -> None:
    attempts = LoginAttempts(free_failures=5)
    fail(attempts, 4)
    assert attempts.wait_seconds(KEY, NOW) == 0
    fail(attempts, 1)
    assert attempts.wait_seconds(KEY, NOW) == 1


def test_waits_double_and_count_from_the_last_failure() -> None:
    attempts = LoginAttempts(free_failures=5)
    fail(attempts, 7)  # 2 past the free ones: 4 s
    assert attempts.wait_seconds(KEY, NOW) == 4
    assert attempts.wait_seconds(KEY, NOW + timedelta(seconds=2.5)) == 2  # rounded up
    assert attempts.wait_seconds(KEY, NOW + timedelta(seconds=4)) == 0
    fail(attempts, 1, NOW + timedelta(seconds=4))
    assert attempts.wait_seconds(KEY, NOW + timedelta(seconds=4)) == 8


def test_waits_stop_growing_at_the_cap() -> None:
    attempts = LoginAttempts(free_failures=5, max_wait_seconds=900)
    fail(attempts, 40)
    assert attempts.wait_seconds(KEY, NOW) == 900


def test_a_success_clears_the_count() -> None:
    attempts = LoginAttempts(free_failures=2)
    fail(attempts, 3)
    attempts.succeeded(KEY)
    assert attempts.wait_seconds(KEY, NOW) == 0
    fail(attempts, 1)
    assert attempts.wait_seconds(KEY, NOW) == 0  # counting starts again


def test_addresses_are_counted_apart() -> None:
    attempts = LoginAttempts(free_failures=1)
    fail(attempts, 1, key="a@example.com")
    assert attempts.wait_seconds("a@example.com", NOW) == 1
    assert attempts.wait_seconds("b@example.com", NOW) == 0


def test_old_failures_are_forgotten() -> None:
    attempts = LoginAttempts(free_failures=5, max_wait_seconds=900, forget_after_seconds=3600)
    fail(attempts, 5)
    later = NOW + timedelta(hours=1)
    assert attempts.wait_seconds(KEY, later) == 0
    fail(attempts, 1, later)
    assert attempts.wait_seconds(KEY, later) == 0  # a fresh count: one failure is free


def test_nothing_is_forgotten_while_a_wait_still_runs() -> None:
    attempts = LoginAttempts(free_failures=1, max_wait_seconds=900, forget_after_seconds=60)
    fail(attempts, 20)
    assert attempts.wait_seconds(KEY, NOW + timedelta(seconds=120)) == 780


def test_memory_stays_bounded() -> None:
    attempts = LoginAttempts(free_failures=5, max_keys=100)
    for n in range(1000):
        attempts.failed(f"user{n}@example.com", NOW + timedelta(milliseconds=n))
    assert len(attempts._failures) <= 100
    assert "user999@example.com" in attempts._failures  # the newest are kept


def test_pruning_forgets_old_entries_first() -> None:
    attempts = LoginAttempts(free_failures=5, max_keys=2, forget_after_seconds=60)
    fail(attempts, 1, key="old@example.com")
    later = NOW + timedelta(hours=2)
    fail(attempts, 6, later, key="new@example.com")
    fail(attempts, 1, later, key="third@example.com")
    assert set(attempts._failures) == {"new@example.com", "third@example.com"}
    assert attempts.wait_seconds("new@example.com", later) == 2
