"""Health check router."""

from __future__ import annotations

from fastapi import APIRouter

from kbbot import __version__
from kbbot.api.deps import ContainerDep
from kbbot.api.schemas.health import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(container: ContainerDep) -> HealthResponse:
    """Report version, configured LLM provider and database reachability."""
    db_ok = await container.app_db_ok()
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        version=__version__,
        environment=container.settings.app.env,
        llm_provider=container.settings.llm.provider,
        db="ok" if db_ok else "error",
    )
