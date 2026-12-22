"""Who is calling, and the refresh tokens that keep a login alive."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from kbbot.domain.ids import new_id
from kbbot.domain.models.common import require, utcnow
from kbbot.domain.models.user import UserRole


@dataclass(frozen=True, slots=True, kw_only=True)
class Principal:
    """The caller, as an access token names them. Every request is served for this tenant.

    A widget visitor (``widget_key_id`` set) has the user role, so the chat is open to them and
    the admin routes are not; ``shop_data`` says whether their questions may use the shop's
    data (design decision 4). Logged-in users may always.
    """

    tenant_id: str
    user_id: str
    role: UserRole
    widget_key_id: str | None = None
    shop_data: bool = True

    def __post_init__(self) -> None:
        require(
            self.widget_key_id is None or self.role is UserRole.USER,
            "A widget visitor has the user role",
        )
        require(self.widget_key_id is not None or self.shop_data, "Users may use shop data")

    @property
    def is_admin(self) -> bool:
        return self.role is UserRole.ADMIN

    @property
    def is_visitor(self) -> bool:
        return self.widget_key_id is not None


@dataclass(frozen=True, slots=True, kw_only=True)
class RefreshToken:
    """A stored refresh token: only its hash, never the token itself.

    All tokens of one login share ``family_id``. A token is used once (``used_at``) and
    replaced; a used or revoked token that comes back ends the whole family.
    """

    tenant_id: str
    user_id: str
    family_id: str
    token_hash: str
    expires_at: datetime
    used_at: datetime | None = None
    revoked_at: datetime | None = None
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        require(len(self.token_hash) == 64, "A refresh token is stored as a SHA-256 hex digest")
