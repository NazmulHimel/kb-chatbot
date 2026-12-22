"""Shared pytest fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kbbot.core.config import Settings
from kbbot.main import create_app
from tests.helpers import isolated_settings, migrate, sign_in


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings isolated from any real .env, with databases in a temp folder."""
    return isolated_settings(tmp_path)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    """A TestClient that runs the app lifespan."""
    with TestClient(create_app(settings)) as test_client:
        yield sign_in(test_client)


@pytest.fixture
def migrated_settings(settings: Settings) -> Settings:
    """Same as ``settings``, with the app database migrated to head."""
    migrate(settings.db.app_db_url)
    return settings


@pytest.fixture
def migrated_client(migrated_settings: Settings) -> Iterator[TestClient]:
    """A TestClient whose app database is migrated (so the ``demo`` tenant is seeded)."""
    with TestClient(create_app(migrated_settings)) as test_client:
        yield sign_in(test_client)
