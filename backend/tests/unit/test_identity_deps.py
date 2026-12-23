"""The caller comes from the access token, and so do the tenant and user in the log lines."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
import structlog
from fastapi.security import HTTPAuthorizationCredentials

from kbbot.api.deps import get_principal, get_tenant_id, get_user_id, require_admin
from kbbot.core.container import Container
from kbbot.core.errors import Forbidden, RateLimited, Unauthenticated
from kbbot.domain.models import Principal, UserRole
from kbbot.infrastructure.security.jwt_tokens import JwtAccessTokens
from kbbot.infrastructure.security.rate_limits import MemoryRateLimiter
from tests.fakes import FixedClock

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)
ANA = Principal(tenant_id="acme", user_id="u-ana", role=UserRole.USER)


def container(calls: str = "100/minute") -> Container:
    tokens = JwtAccessTokens("s" * 32, lifetime=timedelta(minutes=15))
    limiter = MemoryRateLimiter({"api": calls})
    return cast(
        Container,
        SimpleNamespace(access_tokens=tokens, clock=FixedClock(NOW), rate_limiter=limiter),
    )


def credentials(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


async def test_the_token_names_caller_tenant_and_user() -> None:
    app = container()
    structlog.contextvars.clear_contextvars()
    try:
        principal = await get_principal(app, credentials(app.access_tokens.issue(ANA, NOW)))

        assert principal == ANA
        assert await get_tenant_id(principal) == "acme"
        assert await get_user_id(principal) == "u-ana"
        bound: dict[str, Any] = structlog.contextvars.get_contextvars()
        assert (bound["tenant_id"], bound["user_id"]) == ("acme", "u-ana")
    finally:
        structlog.contextvars.clear_contextvars()


async def test_no_or_a_bad_token_is_refused() -> None:
    with pytest.raises(Unauthenticated, match="Please log in"):
        await get_principal(container(), None)
    with pytest.raises(Unauthenticated):
        await get_principal(container(), credentials("not-a-token"))
    assert "tenant_id" not in structlog.contextvars.get_contextvars()


async def test_each_caller_has_their_own_count() -> None:
    app = container("2/minute")
    ana = credentials(app.access_tokens.issue(ANA, NOW))
    ben = credentials(app.access_tokens.issue(replace(ANA, user_id="u-ben"), NOW))
    other_shop = credentials(app.access_tokens.issue(replace(ANA, tenant_id="zed"), NOW))
    for _ in range(2):
        await get_principal(app, ana)
    with pytest.raises(RateLimited) as refused:
        await get_principal(app, ana)
    assert refused.value.retry_after is not None
    assert 0 < refused.value.retry_after <= 60
    assert await get_principal(app, ben) == replace(ANA, user_id="u-ben")
    assert (await get_principal(app, other_shop)).tenant_id == "zed"
    structlog.contextvars.clear_contextvars()


async def test_only_admins_pass_the_admin_check() -> None:
    admin = Principal(tenant_id="acme", user_id="u-1", role=UserRole.ADMIN)
    assert await require_admin(admin) == admin
    with pytest.raises(Forbidden):
        await require_admin(ANA)
