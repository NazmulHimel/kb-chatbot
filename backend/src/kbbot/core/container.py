"""Dependency-injection container: the only place that knows concrete adapters."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from kbbot.core.config import Settings
from kbbot.infrastructure.db.engine import create_engine, ping


@dataclass(slots=True)
class Container:
    """Holds process-wide singletons. Built once in the FastAPI lifespan."""

    settings: Settings
    app_db_engine: AsyncEngine

    async def app_db_ok(self) -> bool:
        """Health probe for the application database."""
        return await ping(self.app_db_engine)

    async def aclose(self) -> None:
        """Release resources held by the singletons."""
        await self.app_db_engine.dispose()


async def build_container(settings: Settings) -> Container:
    """Wire concrete adapters from ``settings``."""
    engine = create_engine(settings.db.app_db_url, echo=settings.db.echo)
    return Container(settings=settings, app_db_engine=engine)
