"""``AccessTokenPort`` with signed JWTs (HS256, PyJWT)."""

from __future__ import annotations

from datetime import datetime, timedelta

import jwt

from kbbot.core.errors import Unauthenticated, ValidationFailed
from kbbot.domain.models import Principal, UserRole

ALGORITHM = "HS256"
ISSUER = "kbbot"
TOKEN_TYPE = "access"  # noqa: S105 - a claim value, not a secret
# A shorter key is easy to guess offline from any token (RFC 7518: at least the hash size).
MIN_SECRET_BYTES = 32


class JwtAccessTokens:
    """Access tokens that need no database: user, tenant and role are signed into them.

    A token stays valid until it expires (15 minutes by default), also for a user who has been
    deactivated meanwhile; the next refresh checks the user again.
    """

    def __init__(self, secret: str, *, lifetime: timedelta) -> None:
        if len(secret.encode()) < MIN_SECRET_BYTES:
            raise ValueError(f"The token secret needs at least {MIN_SECRET_BYTES} bytes")
        self._secret = secret
        self._lifetime = lifetime

    @property
    def lifetime(self) -> timedelta:
        return self._lifetime

    def issue(
        self, principal: Principal, now: datetime, *, lifetime: timedelta | None = None
    ) -> str:
        claims: dict[str, object] = {
            "iss": ISSUER,
            "typ": TOKEN_TYPE,
            "sub": principal.user_id,
            "tid": principal.tenant_id,
            "role": principal.role.value,
            "iat": int(now.timestamp()),
            "exp": int((now + (lifetime or self._lifetime)).timestamp()),
        }
        if principal.widget_key_id is not None:
            claims |= {"wk": principal.widget_key_id, "shop": principal.shop_data}
        return jwt.encode(claims, self._secret, algorithm=ALGORITHM)

    def read(self, token: str, now: datetime) -> Principal:
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],  # never what the token itself says, e.g. "none"
                issuer=ISSUER,
                options={
                    "require": ["iss", "typ", "sub", "tid", "role", "iat", "exp"],
                    # Checked below against our clock, not the system clock.
                    "verify_exp": False,
                    "verify_iat": False,
                },
            )
            sub, tid = claims["sub"], claims["tid"]
            valid = claims["typ"] == TOKEN_TYPE and isinstance(sub, str) and isinstance(tid, str)
            if not (valid and sub and tid):
                raise Unauthenticated("Not a valid login")
            if int(claims["exp"]) <= int(now.timestamp()):
                raise Unauthenticated("The login has expired")
            widget_key, shop = claims.get("wk"), claims.get("shop", True)
            if widget_key is not None and not (isinstance(widget_key, str) and widget_key):
                raise Unauthenticated("Not a valid login")
            if not isinstance(shop, bool):
                raise Unauthenticated("Not a valid login")
            return Principal(
                tenant_id=tid,
                user_id=sub,
                role=UserRole(claims["role"]),
                widget_key_id=widget_key,
                shop_data=shop,
            )
        except (jwt.PyJWTError, ValueError, TypeError, ValidationFailed) as exc:
            raise Unauthenticated("Not a valid login") from exc
