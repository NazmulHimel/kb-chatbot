"""Schemas for logging in, refreshing and logging out."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from kbbot.application.auth.sessions import IssuedLogin
from kbbot.domain.models import User, UserRole
from kbbot.domain.models.user import MAX_EMAIL_LENGTH, MAX_PASSWORD_LENGTH


class LoginRequest(BaseModel):
    """E-mail and password."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=1, max_length=MAX_EMAIL_LENGTH)
    # No minimum beyond 1: a too short password is simply wrong, like any other.
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class RefreshRequest(BaseModel):
    """A refresh token from an earlier login or refresh."""

    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1, max_length=200)


class UserOut(BaseModel):
    """The logged-in user."""

    id: str
    email: str
    role: UserRole
    tenant_id: str

    @classmethod
    def of(cls, user: User) -> UserOut:
        return cls(id=user.id, email=user.email, role=user.role, tenant_id=user.tenant_id)


class LoginOut(BaseModel):
    """A new login. Send `access_token` as `Authorization: Bearer …`; before it expires, swap
    `refresh_token` at /auth/refresh for a new pair. Each refresh token works once."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - the scheme, not a secret
    expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime
    user: UserOut

    @classmethod
    def of(cls, issued: IssuedLogin) -> LoginOut:
        return cls(
            access_token=issued.access_token,
            expires_at=issued.access_expires_at,
            refresh_token=issued.refresh_token,
            refresh_expires_at=issued.refresh_expires_at,
            user=UserOut.of(issued.user),
        )
