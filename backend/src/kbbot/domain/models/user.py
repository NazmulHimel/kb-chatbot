"""People who sign in: the tenant's staff (``admin``) and its chat users (``user``)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from kbbot.domain.ids import new_id
from kbbot.domain.models.common import require, utcnow

MIN_PASSWORD_LENGTH = 12
# Long enough for any pass phrase, short enough that hashing it cannot be used to slow us down.
MAX_PASSWORD_LENGTH = 128
MAX_EMAIL_LENGTH = 254

# Deliberately loose: one "@", no spaces, a dot in the domain. Delivery is not checked.
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class UserRole(StrEnum):
    """What a user may do. Admins may also do everything a user may."""

    ADMIN = "admin"
    USER = "user"


def normalize_email(email: str) -> str:
    """The form an e-mail address is stored and looked up in."""
    return email.strip().lower()


def check_password(password: str) -> None:
    """Raise :class:`ValidationFailed` if ``password`` may not be used.

    Length only, as NIST SP 800-63B advises: no rules about digits or symbols.
    """
    require(
        len(password) >= MIN_PASSWORD_LENGTH,
        f"The password must have at least {MIN_PASSWORD_LENGTH} characters",
    )
    require(
        len(password) <= MAX_PASSWORD_LENGTH,
        f"The password must have at most {MAX_PASSWORD_LENGTH} characters",
    )
    require(bool(password.strip()), "The password must not be only spaces")


@dataclass(frozen=True, slots=True, kw_only=True)
class User:
    """A login. The e-mail address is unique across all tenants, so it alone finds the tenant."""

    tenant_id: str
    email: str
    # Only ever a hash from the password hasher; kept out of repr so it never reaches a log.
    password_hash: str = field(repr=False)
    role: UserRole = UserRole.USER
    active: bool = True
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        require(bool(self.tenant_id), "A user needs a tenant")
        require(self.email == normalize_email(self.email), "The e-mail must be normalised")
        require(len(self.email) <= MAX_EMAIL_LENGTH, "The e-mail address is too long")
        require(bool(_EMAIL.match(self.email)), "This is not an e-mail address")
        require(bool(self.password_hash), "A user needs a password hash")
