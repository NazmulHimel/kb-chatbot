"""Helpers shared by test modules and fixtures (conftest files are not importable)."""

from __future__ import annotations

from alembic import command
from alembic.config import Config

from kbbot.core.config import BACKEND_DIR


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
