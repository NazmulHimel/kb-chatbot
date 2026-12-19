"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from kbbot import __version__
from kbbot.api.v1.router import api_router
from kbbot.core.config import Settings, get_settings
from kbbot.core.container import build_container
from kbbot.core.error_handlers import register_exception_handlers
from kbbot.core.logging import RequestContextMiddleware, configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app. Pass ``settings`` in tests; otherwise ``.env`` is used."""
    settings = settings or get_settings()
    configure_logging(settings.app.log_level, json=settings.app.log_json)
    log = structlog.get_logger("kbbot.app")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = await build_container(settings)
        app.state.container = container
        log.info("app.started", env=settings.app.env, llm_provider=settings.llm.provider)
        try:
            yield
        finally:
            await container.aclose()
            log.info("app.stopped")

    app = FastAPI(
        title=settings.app.name,
        version=__version__,
        debug=settings.app.debug,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.app.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    # Added last so it wraps CORS and sees every request first.
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)
    app.include_router(api_router)
    return app
