"""FastAPI dependencies that expose container singletons and the caller's identity."""

from __future__ import annotations

import re
from typing import Annotated, cast

from fastapi import Depends, Header, Request

from kbbot.core.config import Settings
from kbbot.core.container import Container
from kbbot.core.errors import NotFound, ValidationFailed
from kbbot.core.logging import DEFAULT_TENANT_ID

_TENANT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,35}$")
_USER_ID = re.compile(r"^[\w.@:-]{1,100}$")


def get_container(request: Request) -> Container:
    """Return the container built in the app lifespan."""
    return cast(Container, request.app.state.container)


def get_settings_dep(container: Annotated[Container, Depends(get_container)]) -> Settings:
    """Return the settings the running app was built with."""
    return container.settings


ContainerDep = Annotated[Container, Depends(get_container)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


async def get_tenant_id(
    container: ContainerDep,
    x_tenant_id: Annotated[str | None, Header()] = None,
) -> str:
    """The caller's tenant.

    Until authentication lands (Prompt 13) it comes from the ``X-Tenant-ID`` header
    (default ``demo``); then only this function changes to read the JWT.
    """
    tenant_id = (x_tenant_id or DEFAULT_TENANT_ID).strip()
    if not _TENANT_ID.match(tenant_id):
        raise ValidationFailed("X-Tenant-ID must be 1-36 lowercase letters, digits, - or _")
    if await container.tenants.get(tenant_id) is None:
        raise NotFound(f"Tenant {tenant_id!r} does not exist")
    return tenant_id


def get_user_id(x_user_id: Annotated[str | None, Header()] = None) -> str | None:
    """Optional caller id (``X-User-ID``) until JWT auth; feedback counts distinct users."""
    if x_user_id is None or not x_user_id.strip():
        return None
    user_id = x_user_id.strip()
    if not _USER_ID.match(user_id):
        raise ValidationFailed("X-User-ID must be 1-100 letters, digits or . @ : - _")
    return user_id


TenantDep = Annotated[str, Depends(get_tenant_id)]
UserDep = Annotated[str | None, Depends(get_user_id)]
