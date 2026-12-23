"""FastAPI dependencies that expose container singletons and the caller's identity.

The caller is whoever the access token (``Authorization: Bearer …``) names. Tenant and user
come only from there: no header, query or body field can choose them. Each caller's calls are
counted (``security.rate_limit``); questions have their own limits.
"""

from __future__ import annotations

from typing import Annotated, cast

import structlog
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from kbbot.core.config import RateRule, Settings
from kbbot.core.container import Container
from kbbot.core.errors import Forbidden, Unauthenticated
from kbbot.domain.models import Principal


def get_container(request: Request) -> Container:
    """Return the container built in the app lifespan."""
    return cast(Container, request.app.state.container)


def get_settings_dep(container: Annotated[Container, Depends(get_container)]) -> Settings:
    """Return the settings the running app was built with."""
    return container.settings


ContainerDep = Annotated[Container, Depends(get_container)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]

# auto_error=False: a missing token is our own 401 problem response, not FastAPI's 403.
_bearer = HTTPBearer(auto_error=False, description="The access token from /auth/login")


async def get_principal(
    container: ContainerDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """The logged-in caller; 401 without a valid, unexpired access token."""
    if credentials is None:
        raise Unauthenticated("Please log in")
    principal = container.access_tokens.read(credentials.credentials, container.clock.now())
    # Every later log line of this request names the tenant and user.
    structlog.contextvars.bind_contextvars(tenant_id=principal.tenant_id, user_id=principal.user_id)
    container.rate_limiter.hit(RateRule.API, caller_key(principal))
    return principal


def caller_key(principal: Principal) -> str:
    """Whose calls are counted together: one user, or one widget visitor."""
    return f"{principal.tenant_id}:{principal.user_id}"


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def client_address(request: Request) -> str:
    """The address of the browser or script that called.

    Requests come through the Next.js server, which names the browser in ``X-Forwarded-For``;
    uvicorn takes that address only from proxies it trusts (``--forwarded-allow-ips``, by
    default 127.0.0.1). Next.js keeps an ``X-Forwarded-For`` the browser sent itself, so the
    address is only reliable behind a proxy that replaces it.
    """
    return request.client.host if request.client else "unknown"


ClientAddressDep = Annotated[str, Depends(client_address)]


async def limit_questions(principal: PrincipalDep, container: ContainerDep) -> None:
    """Questions of one caller, and of the caller's tenant together; 429 when over."""
    container.rate_limiter.hit(RateRule.CHAT, caller_key(principal))
    container.rate_limiter.hit(RateRule.TENANT_CHAT, principal.tenant_id)


async def require_user(principal: PrincipalDep) -> Principal:
    """Any login: chat, conversations, feedback. Admins may do everything users may."""
    return principal


async def require_admin(principal: PrincipalDep) -> Principal:
    """Admin role: sources, documents, jobs and everything under /admin."""
    if not principal.is_admin:
        raise Forbidden("This needs an admin login")
    return principal


async def get_tenant_id(principal: PrincipalDep) -> str:
    """The caller's tenant, from the token."""
    return principal.tenant_id


async def get_user_id(principal: PrincipalDep) -> str:
    """The caller's user id, from the token."""
    return principal.user_id


TenantDep = Annotated[str, Depends(get_tenant_id)]
UserDep = Annotated[str, Depends(get_user_id)]
