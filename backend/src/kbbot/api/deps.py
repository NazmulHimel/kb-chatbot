"""FastAPI dependencies that expose container singletons to routers."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import Depends, Request

from kbbot.core.config import Settings
from kbbot.core.container import Container


def get_container(request: Request) -> Container:
    """Return the container built in the app lifespan."""
    return cast(Container, request.app.state.container)


def get_settings_dep(container: Annotated[Container, Depends(get_container)]) -> Settings:
    """Return the settings the running app was built with."""
    return container.settings


ContainerDep = Annotated[Container, Depends(get_container)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
