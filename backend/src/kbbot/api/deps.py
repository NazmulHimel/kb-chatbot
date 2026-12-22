"""FastAPI dependencies that expose container singletons and the caller's identity.

The caller is whoever the access token (``Authorization: Bearer …``) names. Tenant and user
come only from there: no header, query or body field can choose them.
"""

from __future__ import annotations

from typing import Annotated, cast

import structlog
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from kbbot.core.config import Settings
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
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]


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
