"""Create a login, or give one a new password."""

from __future__ import annotations

from dataclasses import replace

from kbbot.core.errors import Conflict, NotFound
from kbbot.domain.models import User, UserRole, check_password, normalize_email
from kbbot.domain.ports import (
    ClockPort,
    PasswordHasherPort,
    RefreshTokenRepository,
    UserRepository,
)


class CreateUser:
    """A new user of a tenant that already exists."""

    def __init__(self, users: UserRepository, hasher: PasswordHasherPort) -> None:
        self._users = users
        self._hasher = hasher

    async def execute(
        self, tenant_id: str, email: str, password: str, *, role: UserRole = UserRole.USER
    ) -> User:
        """``ValidationFailed`` for a bad e-mail or password; ``Conflict`` if the e-mail is used."""
        email = normalize_email(email)
        check_password(password)
        if await self._users.get_by_email(email) is not None:
            raise Conflict("A user with this e-mail address already exists")
        password_hash = await self._hasher.hash(password)
        user = User(tenant_id=tenant_id, email=email, password_hash=password_hash, role=role)
        await self._users.add(user)  # the unique index checks the e-mail again
        return user


class SetPassword:
    """Give a user, found by e-mail, a new password (there is no user management yet).

    Ends all the user's logins: whoever knew the old password is logged out too.
    """

    def __init__(
        self,
        users: UserRepository,
        hasher: PasswordHasherPort,
        refresh_tokens: RefreshTokenRepository,
        clock: ClockPort,
    ) -> None:
        self._users = users
        self._hasher = hasher
        self._refresh = refresh_tokens
        self._clock = clock

    async def execute(self, email: str, password: str) -> User:
        """``NotFound`` for an unknown e-mail, ``ValidationFailed`` for a bad password."""
        user = await self._users.get_by_email(normalize_email(email))
        if user is None:
            raise NotFound("No user has this e-mail address")
        check_password(password)
        updated = replace(
            user, password_hash=await self._hasher.hash(password), updated_at=self._clock.now()
        )
        await self._users.save(updated)
        await self._refresh.revoke_user(user.tenant_id, user.id, updated.updated_at)
        return updated
