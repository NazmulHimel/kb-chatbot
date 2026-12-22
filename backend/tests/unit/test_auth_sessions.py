"""Logging in, refreshing and logging out, with in-memory ports and real signed tokens."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import pytest

from kbbot.application.auth import sessions
from kbbot.application.auth.attempts import LoginAttempts
from kbbot.application.auth.sessions import (
    INVALID_REFRESH,
    WRONG_LOGIN,
    IssueLogin,
    LogIn,
    LoginState,
    LogOut,
    RefreshLogin,
    hash_refresh_token,
)
from kbbot.application.users.manage_users import SetPassword
from kbbot.core.errors import RateLimited, Unauthenticated
from kbbot.domain.models import Principal, User, UserRole
from kbbot.infrastructure.security.jwt_tokens import JwtAccessTokens
from tests.fakes import (
    FakePasswordHasher,
    FixedClock,
    InMemoryRefreshTokenRepository,
    InMemoryUserRepository,
)

PASSWORD = "correct horse battery"
START = datetime(2026, 12, 22, 12, tzinfo=UTC)


@dataclass
class World:
    users: InMemoryUserRepository
    hasher: FakePasswordHasher
    refresh: InMemoryRefreshTokenRepository
    clock: FixedClock
    access: JwtAccessTokens
    state: LoginState
    ana: User

    def issue(self) -> IssueLogin:
        return IssueLogin(self.access, self.refresh, refresh_lifetime=timedelta(days=14))

    def log_in(self) -> LogIn:
        return LogIn(
            users=self.users,
            hasher=self.hasher,
            refresh_tokens=self.refresh,
            issue=self.issue(),
            state=self.state,
            clock=self.clock,
        )

    def refresher(self) -> RefreshLogin:
        return RefreshLogin(
            users=self.users, refresh_tokens=self.refresh, issue=self.issue(), clock=self.clock
        )


@pytest.fixture
async def world() -> World:
    users = InMemoryUserRepository()
    ana = User(
        tenant_id="demo",
        email="ana@example.com",
        password_hash=f"hashed:{PASSWORD}",
        role=UserRole.ADMIN,
    )
    await users.add(ana)
    return World(
        users=users,
        hasher=FakePasswordHasher(),
        refresh=InMemoryRefreshTokenRepository(),
        clock=FixedClock(START),
        access=JwtAccessTokens("s" * 32, lifetime=timedelta(minutes=15)),
        state=LoginState(LoginAttempts(free_failures=3, max_wait_seconds=60)),
        ana=ana,
    )


# --------------------------------------------------------------------------- log in


async def test_log_in_hands_out_both_tokens(world: World) -> None:
    issued = await world.log_in().execute(" ANA@example.com ", PASSWORD)

    assert issued.user == world.ana
    principal = Principal(tenant_id="demo", user_id=world.ana.id, role=UserRole.ADMIN)
    assert world.access.read(issued.access_token, START) == principal
    assert issued.access_expires_at == START + timedelta(minutes=15)
    assert issued.refresh_expires_at == START + timedelta(days=14)
    (stored,) = world.refresh.items.values()
    assert stored.token_hash == hash_refresh_token(issued.refresh_token)
    assert issued.refresh_token not in stored.token_hash  # only the hash is kept
    assert (stored.user_id, stored.tenant_id, stored.expires_at) == (
        world.ana.id,
        "demo",
        issued.refresh_expires_at,
    )
    assert issued.access_token not in repr(issued)
    assert issued.refresh_token not in repr(issued)


async def test_every_login_is_a_family_of_its_own(world: World) -> None:
    await world.log_in().execute("ana@example.com", PASSWORD)
    await world.log_in().execute("ana@example.com", PASSWORD)
    families = {t.family_id for t in world.refresh.items.values()}
    assert len(families) == 2


async def test_wrong_password_unknown_address_and_inactive_user_look_the_same(
    world: World,
) -> None:
    await world.users.save(replace(world.ana, active=False))
    await world.users.add(
        User(tenant_id="demo", email="bo@example.com", password_hash=f"hashed:{PASSWORD}")
    )
    log_in = world.log_in()
    errors = []
    for email, password in [
        ("bo@example.com", "wrong password"),
        ("nobody@example.com", PASSWORD),
        ("ana@example.com", PASSWORD),  # right password, deactivated user
    ]:
        with pytest.raises(Unauthenticated) as caught:
            await log_in.execute(email, password)
        errors.append((type(caught.value), caught.value.message))

    assert errors == [(Unauthenticated, WRONG_LOGIN)] * 3
    assert world.refresh.items == {}
    # The unknown address was checked against a stand-in hash, so it took as long.
    stand_in = world.hasher.verified[1][0]
    assert stand_in.startswith("hashed:")
    assert stand_in not in (f"hashed:{PASSWORD}", world.ana.password_hash)


async def test_the_stand_in_hash_is_made_once(world: World) -> None:
    for _ in range(2):
        with pytest.raises(Unauthenticated):
            await world.log_in().execute("nobody@example.com", PASSWORD)
    assert len(world.hasher.hashed) == 1
    assert world.hasher.verified[0][0] == world.hasher.verified[1][0]


async def test_repeated_failures_have_to_wait_even_with_the_right_password(
    world: World,
) -> None:
    log_in = world.log_in()
    for _ in range(3):
        with pytest.raises(Unauthenticated):
            await log_in.execute("ana@example.com", "wrong password")

    with pytest.raises(RateLimited) as caught:
        await log_in.execute("Ana@Example.com", PASSWORD)  # counted by the normalised address
    assert caught.value.retry_after == 1
    checks = len(world.hasher.verified)

    world.clock.advance(seconds=1)
    await log_in.execute("ana@example.com", PASSWORD)
    assert len(world.hasher.verified) == checks + 1
    assert world.state.attempts.wait_seconds("ana@example.com", world.clock.now()) == 0


async def test_unknown_addresses_are_slowed_down_too(world: World) -> None:
    for _ in range(3):
        with pytest.raises(Unauthenticated):
            await world.log_in().execute("nobody@example.com", PASSWORD)
    with pytest.raises(RateLimited):
        await world.log_in().execute("nobody@example.com", PASSWORD)


async def test_an_old_hash_is_renewed_at_login(world: World) -> None:
    await world.users.save(replace(world.ana, password_hash=f"old:{PASSWORD}"))
    world.clock.advance(hours=1)

    await world.log_in().execute("ana@example.com", PASSWORD)

    stored = await world.users.get("demo", world.ana.id)
    assert stored is not None
    assert stored.password_hash == f"hashed:{PASSWORD}"
    assert stored.updated_at == world.clock.now()


async def test_a_current_hash_is_left_alone(world: World) -> None:
    await world.log_in().execute("ana@example.com", PASSWORD)
    assert world.hasher.hashed == []
    assert await world.users.get("demo", world.ana.id) == world.ana


async def test_log_in_clears_away_expired_refresh_tokens(world: World) -> None:
    old = await world.log_in().execute("ana@example.com", PASSWORD)
    world.clock.advance(days=15)

    await world.log_in().execute("ana@example.com", PASSWORD)

    assert world.refresh.expired_deleted_at == [START, world.clock.now()]
    assert await world.refresh.get_by_hash(hash_refresh_token(old.refresh_token)) is None


# --------------------------------------------------------------------------- refresh


async def test_refresh_swaps_the_token_for_a_new_pair(world: World) -> None:
    first = await world.log_in().execute("ana@example.com", PASSWORD)
    world.clock.advance(minutes=14)

    second = await world.refresher().execute(first.refresh_token)

    assert second.refresh_token != first.refresh_token
    assert second.access_expires_at == world.clock.now() + timedelta(minutes=15)
    assert second.refresh_expires_at == world.clock.now() + timedelta(days=14)
    old = await world.refresh.get_by_hash(hash_refresh_token(first.refresh_token))
    new = await world.refresh.get_by_hash(hash_refresh_token(second.refresh_token))
    assert old is not None
    assert new is not None
    assert old.used_at == world.clock.now()
    assert new.family_id == old.family_id
    third = await world.refresher().execute(second.refresh_token)
    assert third.user == world.ana


async def test_a_refresh_token_used_twice_ends_the_whole_login(world: World) -> None:
    first = await world.log_in().execute("ana@example.com", PASSWORD)
    other = await world.log_in().execute("ana@example.com", PASSWORD)  # another device
    second = await world.refresher().execute(first.refresh_token)

    with pytest.raises(Unauthenticated, match=INVALID_REFRESH):
        await world.refresher().execute(first.refresh_token)  # copied by someone
    with pytest.raises(Unauthenticated):
        await world.refresher().execute(second.refresh_token)  # the rightful owner too

    assert await world.refresher().execute(other.refresh_token)  # other logins go on


async def test_losing_the_race_for_a_token_counts_as_reuse(world: World) -> None:
    first = await world.log_in().execute("ana@example.com", PASSWORD)
    world.refresh.lose_races = True

    with pytest.raises(Unauthenticated):
        await world.refresher().execute(first.refresh_token)

    assert all(t.revoked_at is not None for t in world.refresh.items.values())
    assert len(world.refresh.items) == 1  # no new token was handed out


@pytest.mark.parametrize("token", ["", "made-up", "x" * 43])
async def test_unknown_refresh_tokens_are_refused(world: World, token: str) -> None:
    with pytest.raises(Unauthenticated, match=INVALID_REFRESH):
        await world.refresher().execute(token)


async def test_an_expired_refresh_token_is_refused(world: World) -> None:
    first = await world.log_in().execute("ana@example.com", PASSWORD)
    world.clock.advance(days=14)
    with pytest.raises(Unauthenticated):
        await world.refresher().execute(first.refresh_token)
    world.clock.advance(seconds=-1)
    assert await world.refresher().execute(first.refresh_token)


async def test_a_deactivated_or_deleted_user_cannot_refresh(world: World) -> None:
    first = await world.log_in().execute("ana@example.com", PASSWORD)
    await world.users.save(replace(world.ana, active=False))
    with pytest.raises(Unauthenticated):
        await world.refresher().execute(first.refresh_token)
    (stored,) = world.refresh.items.values()
    assert stored.revoked_at == START

    await world.users.save(world.ana)
    second = await world.log_in().execute("ana@example.com", PASSWORD)
    del world.users.items[world.ana.id]
    with pytest.raises(Unauthenticated):
        await world.refresher().execute(second.refresh_token)


async def test_a_new_role_shows_in_the_next_access_token(world: World) -> None:
    first = await world.log_in().execute("ana@example.com", PASSWORD)
    await world.users.save(replace(world.ana, role=UserRole.USER))
    second = await world.refresher().execute(first.refresh_token)
    assert not world.access.read(second.access_token, world.clock.now()).is_admin


# --------------------------------------------------------------------------- log out


async def test_log_out_ends_the_login(world: World) -> None:
    first = await world.log_in().execute("ana@example.com", PASSWORD)
    second = await world.refresher().execute(first.refresh_token)
    other = await world.log_in().execute("ana@example.com", PASSWORD)

    await LogOut(world.refresh, world.clock).execute(first.refresh_token)  # an old one is enough

    with pytest.raises(Unauthenticated):
        await world.refresher().execute(second.refresh_token)
    assert await world.refresher().execute(other.refresh_token)


async def test_log_out_with_an_unknown_token_does_nothing(world: World) -> None:
    await world.log_in().execute("ana@example.com", PASSWORD)
    await LogOut(world.refresh, world.clock).execute("made-up")
    assert all(t.revoked_at is None for t in world.refresh.items.values())


async def test_a_new_password_ends_every_login_of_that_user(world: World) -> None:
    mine = await world.log_in().execute("ana@example.com", PASSWORD)
    bo = User(tenant_id="demo", email="bo@example.com", password_hash=f"hashed:{PASSWORD}")
    await world.users.add(bo)
    theirs = await world.log_in().execute("bo@example.com", PASSWORD)

    await SetPassword(world.users, world.hasher, world.refresh, world.clock).execute(
        "ana@example.com", "a brand new pass phrase"
    )

    with pytest.raises(Unauthenticated):
        await world.refresher().execute(mine.refresh_token)
    assert await world.refresher().execute(theirs.refresh_token)


async def test_a_success_starts_the_count_again(world: World) -> None:
    log_in = world.log_in()
    for _ in range(2):
        with pytest.raises(Unauthenticated):
            await log_in.execute("ana@example.com", "wrong password")
    await log_in.execute("ana@example.com", PASSWORD)
    for _ in range(2):
        with pytest.raises(Unauthenticated):
            await log_in.execute("ana@example.com", "wrong password")
    await log_in.execute("ana@example.com", PASSWORD)  # 4 failures in all, but never 3 in a row


async def test_only_a_reused_token_is_reported_as_one(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    warnings: list[str] = []
    monkeypatch.setattr(sessions.log, "warning", lambda event, **_: warnings.append(event))
    ended = await world.log_in().execute("ana@example.com", PASSWORD)
    await LogOut(world.refresh, world.clock).execute(ended.refresh_token)
    with pytest.raises(Unauthenticated):
        await world.refresher().execute(ended.refresh_token)  # logged out: nothing suspicious
    assert warnings == []

    first = await world.log_in().execute("ana@example.com", PASSWORD)
    await world.refresher().execute(first.refresh_token)
    with pytest.raises(Unauthenticated):
        await world.refresher().execute(first.refresh_token)
    assert warnings == ["auth.refresh_reused"]
