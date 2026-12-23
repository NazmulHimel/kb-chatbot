"""Helpers shared by test modules and fixtures (conftest files are not importable)."""

from __future__ import annotations

from pathlib import Path
from typing import cast

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kbbot.core.config import (
    BACKEND_DIR,
    DatabaseSettings,
    EmbeddingSettings,
    IngestionSettings,
    JobSettings,
    SecuritySettings,
    Settings,
    VectorSettings,
)
from kbbot.core.container import Container
from kbbot.domain.models import Principal, UserRole

# Tests send many requests from one caller; rate-limit tests set their own small limits.
NO_RATE_LIMITS = SecuritySettings(
    rate_limit="100000/minute",
    chat_rate_limit="100000/minute",
    tenant_chat_rate_limit="100000/minute",
    login_rate_limit="100000/minute",
    widget_session_rate_limit="100000/minute",
    widget_key_rate_limit="100000/minute",
)


def isolated_settings(folder: Path) -> Settings:
    """Settings isolated from any real .env, with databases in ``folder``."""
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        db=DatabaseSettings(
            app_db_url=f"sqlite+aiosqlite:///{(folder / 'app.db').as_posix()}",
            shop_db_path=folder / "shop.db",
        ),
        vector=VectorSettings(sqlite_path=folder / "vectors.db"),
        ingestion=IngestionSettings(upload_dir=folder / "uploads"),
        embedding=EmbeddingSettings(preload=False),  # never load (or download) real models
        jobs=JobSettings(scheduler_enabled=False),
        security=NO_RATE_LIMITS,
        hf_home=folder / "hf-cache",
    )


def alembic_config(url: str) -> Config:
    """Alembic config for ``url`` that leaves the test's logging alone."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    config.attributes["configure_logger"] = False
    return config


def migrate(url: str, revision: str = "head") -> None:
    """Upgrade the database at ``url`` (call from sync code: Alembic runs its own loop)."""
    command.upgrade(alembic_config(url), revision)


def bearer(
    target: TestClient | FastAPI | Container,
    user_id: str = "tester",
    *,
    tenant_id: str = "demo",
    role: UserRole = UserRole.ADMIN,
    widget_key_id: str | None = None,
    shop_data: bool = True,
) -> dict[str, str]:
    """An ``Authorization`` header for this caller, signed by the running app.

    Access tokens need no stored user, so tests name any user and tenant they like. With
    ``widget_key_id`` the caller is a widget visitor (give ``role=UserRole.USER``).
    """
    if isinstance(target, TestClient):
        target = cast(FastAPI, target.app)
    container = target if isinstance(target, Container) else target.state.container
    principal = Principal(
        tenant_id=tenant_id,
        user_id=user_id,
        role=role,
        widget_key_id=widget_key_id,
        shop_data=shop_data,
    )
    token = container.access_tokens.issue(principal, container.clock.now())
    return {"Authorization": f"Bearer {token}"}


def sign_in(client: TestClient, **caller: object) -> TestClient:
    """Send every later request of ``client`` as this caller (an admin of ``demo`` by default)."""
    client.headers.update(bearer(client, **caller))  # type: ignore[arg-type]
    return client
