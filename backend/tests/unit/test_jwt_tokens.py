"""Signed access tokens: what they carry, and every way a token is refused."""

from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest

from kbbot.core.errors import Unauthenticated
from kbbot.domain.models import Principal, UserRole
from kbbot.infrastructure.security.jwt_tokens import JwtAccessTokens

SECRET = "s" * 32
NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)
ADMIN = Principal(tenant_id="demo", user_id="u-1", role=UserRole.ADMIN)


def tokens(secret: str = SECRET) -> JwtAccessTokens:
    return JwtAccessTokens(secret, lifetime=timedelta(minutes=15))


def claims(**changes: Any) -> dict[str, Any]:
    base = {
        "iss": "kbbot",
        "typ": "access",
        "sub": "u-1",
        "tid": "demo",
        "role": "admin",
        "iat": int(NOW.timestamp()),
        "exp": int((NOW + timedelta(minutes=15)).timestamp()),
    }
    return {k: v for k, v in (base | changes).items() if v is not None}


def test_a_token_names_its_caller_until_it_expires() -> None:
    signer = tokens()
    token = signer.issue(ADMIN, NOW)

    assert signer.read(token, NOW) == ADMIN
    assert signer.read(token, NOW + timedelta(minutes=14, seconds=59)) == ADMIN
    with pytest.raises(Unauthenticated, match="expired"):
        signer.read(token, NOW + timedelta(minutes=15))
    assert signer.lifetime == timedelta(minutes=15)


def test_role_and_tenant_are_signed_in() -> None:
    user = Principal(tenant_id="acme", user_id="u-2", role=UserRole.USER)
    token = tokens().issue(user, NOW)
    payload = jwt.decode(token, options={"verify_signature": False})
    assert (payload["tid"], payload["sub"], payload["role"]) == ("acme", "u-2", "user")
    assert not tokens().read(token, NOW).is_admin
    assert tokens().read(tokens().issue(ADMIN, NOW), NOW).is_admin


def test_a_token_signed_with_another_secret_is_refused() -> None:
    token = tokens("x" * 32).issue(ADMIN, NOW)
    with pytest.raises(Unauthenticated, match="Not a valid login"):
        tokens().read(token, NOW)


def test_a_changed_token_is_refused() -> None:
    token = tokens().issue(ADMIN, NOW)
    header, _, signature = token.split(".")
    forged = jwt.encode(claims(role="admin", tid="acme"), "guess" * 8, algorithm="HS256")
    with pytest.raises(Unauthenticated):
        tokens().read(f"{header}.{forged.split('.')[1]}.{signature}", NOW)


@pytest.mark.parametrize("algorithm", ["HS384", "HS512"])
def test_only_hs256_is_accepted(algorithm: str) -> None:
    secret = "s" * 64  # long enough for either, so only the algorithm is wrong
    token = jwt.encode(claims(), secret, algorithm=algorithm)
    with pytest.raises(Unauthenticated):
        tokens(secret).read(token, NOW)


def test_an_unsigned_token_is_refused() -> None:
    token = jwt.encode(claims(), None, algorithm="none")  # type: ignore[arg-type]
    with pytest.raises(Unauthenticated):
        tokens().read(token, NOW)


@pytest.mark.parametrize(
    "changes",
    [
        {"typ": "refresh"},
        {"iss": "someone-else"},
        {"role": "owner"},
        {"sub": ""},
        {"tid": ""},
        {"sub": 7},
        {"tid": ["demo"]},
        {"exp": "soon"},
        *({name: None} for name in ("iss", "typ", "sub", "tid", "role", "iat", "exp")),
    ],
)
def test_tokens_without_the_expected_claims_are_refused(changes: dict[str, Any]) -> None:
    token = jwt.encode(claims(**changes), SECRET, algorithm="HS256")
    with pytest.raises(Unauthenticated, match="Not a valid login"):
        tokens().read(token, NOW)


@pytest.mark.parametrize("token", ["", "abc", "a.b.c", "Bearer x.y.z"])
def test_garbage_is_refused(token: str) -> None:
    with pytest.raises(Unauthenticated):
        tokens().read(token, NOW)


def test_the_secret_must_be_long_enough() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        tokens("s" * 31)
    assert tokens("ক" * 11)  # 33 bytes in UTF-8
