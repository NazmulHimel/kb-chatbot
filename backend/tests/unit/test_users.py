"""Users: e-mail and password rules, creating a login, setting a new password."""

from datetime import UTC, datetime

import pytest

from kbbot.application.users.manage_users import CreateUser, SetPassword
from kbbot.core.errors import Conflict, NotFound, ValidationFailed
from kbbot.domain.models import User, UserRole, check_password, normalize_email
from kbbot.domain.models.user import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from tests.fakes import (
    FakePasswordHasher,
    FixedClock,
    InMemoryRefreshTokenRepository,
    InMemoryUserRepository,
)

GOOD = "correct horse battery"


def user(**changes: object) -> User:
    values: dict[str, object] = {
        "tenant_id": "demo",
        "email": "ana@example.com",
        "password_hash": "hashed:x",
    }
    return User(**(values | changes))  # type: ignore[arg-type]


# --------------------------------------------------------------------------- domain


def test_email_is_stored_trimmed_and_in_lower_case() -> None:
    assert normalize_email("  Ana@Example.COM ") == "ana@example.com"
    with pytest.raises(ValidationFailed, match="normalised"):
        user(email="Ana@example.com")


@pytest.mark.parametrize(
    "email", ["ana", "ana@", "@example.com", "ana@example", "a na@example.com", "a@b@c.com"]
)
def test_not_an_email_address(email: str) -> None:
    with pytest.raises(ValidationFailed, match="e-mail"):
        user(email=email)


def test_overlong_email_is_refused() -> None:
    with pytest.raises(ValidationFailed, match="too long"):
        user(email="a" * 243 + "@example.com")  # 255 characters
    assert user(email="a" * 242 + "@example.com")  # 254


def test_user_needs_a_tenant_and_a_hash() -> None:
    with pytest.raises(ValidationFailed, match="tenant"):
        user(tenant_id="")
    with pytest.raises(ValidationFailed, match="hash"):
        user(password_hash="")


def test_defaults_and_hidden_hash() -> None:
    plain = user(password_hash="$argon2id$secret")
    assert (plain.role, plain.active) == (UserRole.USER, True)
    assert "secret" not in repr(plain)


def test_password_length_limits() -> None:
    check_password("x" * MIN_PASSWORD_LENGTH)
    check_password("x" * MAX_PASSWORD_LENGTH)
    with pytest.raises(ValidationFailed, match="at least 12"):
        check_password("x" * (MIN_PASSWORD_LENGTH - 1))
    with pytest.raises(ValidationFailed, match="at most 128"):
        check_password("x" * (MAX_PASSWORD_LENGTH + 1))
    with pytest.raises(ValidationFailed, match="spaces"):
        check_password(" " * MIN_PASSWORD_LENGTH)


def test_password_needs_no_digits_or_symbols() -> None:
    check_password("only lower case words")
    check_password("পাসওয়ার্ড বাংলায় লেখা")


# --------------------------------------------------------------------------- CreateUser


async def test_create_user_stores_only_the_hash() -> None:
    users, hasher = InMemoryUserRepository(), FakePasswordHasher()

    created = await CreateUser(users, hasher).execute(
        "demo", " Ana@Example.com ", GOOD, role=UserRole.ADMIN
    )

    assert created.email == "ana@example.com"
    assert created.role is UserRole.ADMIN
    assert created.password_hash == f"hashed:{GOOD}"
    assert list(users.items.values()) == [created]


async def test_create_user_is_a_plain_user_by_default() -> None:
    created = await CreateUser(InMemoryUserRepository(), FakePasswordHasher()).execute(
        "demo", "ana@example.com", GOOD
    )
    assert created.role is UserRole.USER


async def test_email_taken_in_any_tenant_is_a_conflict() -> None:
    users, hasher = InMemoryUserRepository(), FakePasswordHasher()
    create = CreateUser(users, hasher)
    await create.execute("demo", "ana@example.com", GOOD)

    with pytest.raises(Conflict):
        await create.execute("acme", "ANA@example.com", "another password")

    assert len(users.items) == 1
    assert hasher.hashed == [GOOD]  # no slow hash for a login that cannot be created


async def test_bad_password_or_email_stores_nothing() -> None:
    users, hasher = InMemoryUserRepository(), FakePasswordHasher()
    create = CreateUser(users, hasher)

    with pytest.raises(ValidationFailed):
        await create.execute("demo", "ana@example.com", "short")
    with pytest.raises(ValidationFailed):
        await create.execute("demo", "not an address", GOOD)

    assert users.items == {}
    assert hasher.hashed == [GOOD]  # the password was fine in the second call


# --------------------------------------------------------------------------- SetPassword


async def test_set_password_replaces_the_hash() -> None:
    users, hasher = InMemoryUserRepository(), FakePasswordHasher()
    clock = FixedClock(datetime(2026, 12, 22, 17, tzinfo=UTC))
    original = await CreateUser(users, hasher).execute(
        "demo", "ana@example.com", GOOD, role=UserRole.ADMIN
    )
    clock.advance(hours=1)

    updated = await SetPassword(users, hasher, InMemoryRefreshTokenRepository(), clock).execute(
        " ANA@example.com", "a new pass phrase"
    )

    assert updated.password_hash == "hashed:a new pass phrase"
    assert updated.updated_at == clock.now()
    assert (updated.id, updated.role, updated.created_at) == (
        original.id,
        original.role,
        original.created_at,
    )
    assert users.items[original.id] == updated


async def test_set_password_for_unknown_email() -> None:
    with pytest.raises(NotFound):
        await SetPassword(
            InMemoryUserRepository(),
            FakePasswordHasher(),
            InMemoryRefreshTokenRepository(),
            FixedClock(),
        ).execute("nobody@example.com", GOOD)


async def test_set_password_refuses_a_bad_password() -> None:
    users, hasher = InMemoryUserRepository(), FakePasswordHasher()
    original = await CreateUser(users, hasher).execute("demo", "ana@example.com", GOOD)

    with pytest.raises(ValidationFailed):
        await SetPassword(users, hasher, InMemoryRefreshTokenRepository(), FixedClock()).execute(
            "ana@example.com", "short"
        )

    assert users.items[original.id] == original
