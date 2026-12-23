"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from kbbot import __version__
from kbbot.api.middleware import BodySizeLimitMiddleware, SecurityHeadersMiddleware
from kbbot.api.v1.router import api_router
from kbbot.application.tenants.ensure_tenant import EnsureTenant
from kbbot.core.config import Settings, get_settings, production_problems
from kbbot.core.container import Container, build_container
from kbbot.core.error_handlers import register_exception_handlers
from kbbot.core.errors import DomainError
from kbbot.core.logging import DEFAULT_TENANT_ID, RequestContextMiddleware, configure_logging

log = structlog.get_logger("kbbot.app")

UPLOAD_PATH = "/api/v1/sources/upload"
# Room for the form's other fields and the multipart boundaries around the file.
UPLOAD_OVERHEAD_BYTES = 1024 * 1024
DOCS_PATHS = ("/docs", "/docs/oauth2-redirect", "/redoc")


class ConfigurationError(RuntimeError):
    """The settings may not be used: the app refuses to start."""


async def seed_demo_tenant(container: Container) -> None:
    """Create the ``demo`` tenant outside production, once the database is migrated."""
    if container.settings.app.env == "production":
        return
    db = await container.app_db_status()
    if db != "ok":
        log.warning("app.db_not_ready", db=db, hint="run: .\\tasks.ps1 migrate")
        return
    await EnsureTenant(container.tenants).execute(DEFAULT_TENANT_ID, "Demo shop")


async def recover_interrupted_jobs(container: Container) -> None:
    """Jobs never survive a restart: fail the ones the last process left unfinished."""
    if await container.app_db_status() == "ok":
        await container.recover_jobs()


async def warm_up_models(container: Container) -> None:
    """Load the local models. Never fails: whatever is missing is loaded again on first use."""
    started = time.perf_counter()
    try:
        await container.warm_up()
    except DomainError as exc:  # e.g. the "ml" extra is not installed
        log.warning("models.not_loaded", error=exc.message)
    except Exception as exc:  # e.g. no connection to download them
        log.error("models.not_loaded", exc_info=exc)
    else:
        log.info("models.ready", duration_ms=round((time.perf_counter() - started) * 1000, 2))


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app. Pass ``settings`` in tests; otherwise ``.env`` is used."""
    settings = settings or get_settings()
    configure_logging(settings.app.log_level, json=settings.app.log_json)
    if problems := production_problems(settings):
        raise ConfigurationError(
            "Refusing to start in production:\n" + "\n".join(f"- {p}" for p in problems)
        )
    production = settings.app.env == "production"

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = await build_container(settings)
        app.state.container = container
        warm_up: asyncio.Task[None] | None = None
        try:
            await seed_demo_tenant(container)
            await recover_interrupted_jobs(container)
            log.info("app.started", env=settings.app.env, llm_provider=settings.llm.provider)
            if settings.embedding.preload:  # requests are served meanwhile
                warm_up = asyncio.create_task(warm_up_models(container))
            if settings.jobs.scheduler_enabled:
                container.start_scheduler()
            yield
        finally:
            if warm_up is not None:
                warm_up.cancel()
                await asyncio.wait([warm_up])
            await container.aclose()
            log.info("app.stopped")

    app = FastAPI(
        title=settings.app.name,
        version=__version__,
        debug=settings.app.debug,
        lifespan=lifespan,
        # No API description in production: it would map every endpoint for an attacker.
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    # The last one added runs first: request id, headers, body size, CORS, then the app.
    if settings.app.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.app.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Request-ID"],
        )
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.security.max_body_bytes,
        max_bytes_by_path={
            UPLOAD_PATH: settings.ingestion.max_upload_bytes + UPLOAD_OVERHEAD_BYTES
        },
    )
    app.add_middleware(SecurityHeadersMiddleware, unrestricted_paths=DOCS_PATHS)
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)
    app.include_router(api_router)
    return app
