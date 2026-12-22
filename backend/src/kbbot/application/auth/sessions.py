"""Log in with e-mail and password, refresh a login, end a login."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import NoReturn

import structlog

from kbbot.application.auth.attempts import LoginAttempts
from kbbot.core.errors import RateLimited, Unauthenticated
from kbbot.domain.ids import new_id
from kbbot.domain.models import Principal, RefreshToken, User, normalize_email
from kbbot.domain.ports import (
    AccessTokenPort,
    ClockPort,
    PasswordHasherPort,
    RefreshTokenRepository,
    UserRepository,
)

log = structlog.get_logger(__name__)

WRONG_LOGIN = "Wrong e-mail or password"
INVALID_REFRESH = "The login has ended. Please log in again."


def new_refresh_token() -> str:
    """256 random bits, URL-safe."""
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> str:
    """What is stored. A fast hash is enough: the token is random, not a password."""
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True, slots=True, kw_only=True)
class IssuedLogin:
    """What a successful login or refresh hands out. The tokens are kept out of repr."""

    user: User
    access_token: str = field(repr=False)
    access_expires_at: datetime
    refresh_token: str = field(repr=False)
    refresh_expires_at: datetime


@dataclass(slots=True)
class LoginState:
    """Kept between requests: failed attempts, and a hash to check unknown addresses against."""

    attempts: LoginAttempts
    dummy_hash: str | None = None


class IssueLogin:
    """A new access token and refresh token for ``user``, in the login ``family_id``."""

    def __init__(
        self,
        access_tokens: AccessTokenPort,
        refresh_tokens: RefreshTokenRepository,
        *,
        refresh_lifetime: timedelta,
    ) -> None:
        self._access = access_tokens
        self._refresh = refresh_tokens
        self._refresh_lifetime = refresh_lifetime

    async def execute(self, user: User, *, family_id: str, now: datetime) -> IssuedLogin:
        principal = Principal(tenant_id=user.tenant_id, user_id=user.id, role=user.role)
        refresh = new_refresh_token()
        stored = RefreshToken(
            tenant_id=user.tenant_id,
            user_id=user.id,
            family_id=family_id,
            token_hash=hash_refresh_token(refresh),
            expires_at=now + self._refresh_lifetime,
            created_at=now,
            updated_at=now,
        )
        await self._refresh.add(stored)
        return IssuedLogin(
            user=user,
            access_token=self._access.issue(principal, now),
            access_expires_at=now + self._access.lifetime,
            refresh_token=refresh,
            refresh_expires_at=stored.expires_at,
        )


class LogIn:
    """E-mail and password in, a new login out.

    An unknown address, a wrong password and a deactivated user get the same answer, and an
    unknown address is checked against a stand-in hash so that it takes as long.
    """

    def __init__(
        self,
        *,
        users: UserRepository,
        hasher: PasswordHasherPort,
        refresh_tokens: RefreshTokenRepository,
        issue: IssueLogin,
        state: LoginState,
        clock: ClockPort,
    ) -> None:
        self._users = users
        self._hasher = hasher
        self._refresh = refresh_tokens
        self._issue = issue
        self._state = state
        self._clock = clock

    async def execute(self, email: str, password: str) -> IssuedLogin:
        key = normalize_email(email)
        now = self._clock.now()
        attempts = self._state.attempts
        if wait := attempts.wait_seconds(key, now):
            raise RateLimited(
                "Too many wrong passwords. Please wait and try again.", retry_after=wait
            )
        user = await self._users.get_by_email(key)
        if user is None:
            await self._hasher.verify(await self._dummy_hash(), password)
            matches = False
        else:
            matches = await self._hasher.verify(user.password_hash, password) and user.active
        if user is None or not matches:
            attempts.failed(key, now)
            log.info("auth.login_failed")
            raise Unauthenticated(WRONG_LOGIN)
        attempts.succeeded(key)
        if self._hasher.needs_rehash(user.password_hash):  # made with weaker settings
            user = replace(user, password_hash=await self._hasher.hash(password), updated_at=now)
            await self._users.save(user)
        await self._refresh.delete_expired(now)
        log.info("auth.logged_in", user_id=user.id)
        return await self._issue.execute(user, family_id=new_id(), now=now)

    async def _dummy_hash(self) -> str:
        if self._state.dummy_hash is None:
            self._state.dummy_hash = await self._hasher.hash(secrets.token_urlsafe(16))
        return self._state.dummy_hash


class RefreshLogin:
    """A refresh token in, a new pair out; the old token is used up.

    A used or revoked token that comes back means it was copied: the whole login ends.
    """

    def __init__(
        self,
        *,
        users: UserRepository,
        refresh_tokens: RefreshTokenRepository,
        issue: IssueLogin,
        clock: ClockPort,
    ) -> None:
        self._users = users
        self._refresh = refresh_tokens
        self._issue = issue
        self._clock = clock

    async def execute(self, refresh_token: str) -> IssuedLogin:
        now = self._clock.now()
        stored = await self._refresh.get_by_hash(hash_refresh_token(refresh_token))
        if stored is None or stored.revoked_at is not None or stored.expires_at <= now:
            raise Unauthenticated(INVALID_REFRESH)
        user = await self._users.get(stored.tenant_id, stored.user_id)
        if user is None or not user.active:
            await self._end(stored, "auth.refresh_inactive_user")
        # Used before, or by another request just now: either way a copy is around.
        if not await self._refresh.use(stored.id, now):
            await self._end(stored, "auth.refresh_reused")
        return await self._issue.execute(user, family_id=stored.family_id, now=now)

    async def _end(self, stored: RefreshToken, event: str) -> NoReturn:
        await self._refresh.revoke_family(stored.family_id, self._clock.now())
        log.warning(event, user_id=stored.user_id, family_id=stored.family_id)
        raise Unauthenticated(INVALID_REFRESH)


class LogOut:
    """End the login a refresh token belongs to. Unknown tokens are ignored."""

    def __init__(self, refresh_tokens: RefreshTokenRepository, clock: ClockPort) -> None:
        self._refresh = refresh_tokens
        self._clock = clock

    async def execute(self, refresh_token: str) -> None:
        stored = await self._refresh.get_by_hash(hash_refresh_token(refresh_token))
        if stored is not None:
            await self._refresh.revoke_family(stored.family_id, self._clock.now())
