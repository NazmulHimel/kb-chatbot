"""Shared pytest fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kbbot.core.config import (
    DatabaseSettings,
    EmbeddingSettings,
    IngestionSettings,
    JobSettings,
    Settings,
    VectorSettings,
)
from kbbot.main import create_app
from tests.helpers import migrate


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings isolated from any real .env, with databases in a temp folder."""
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        db=DatabaseSettings(
            app_db_url=f"sqlite+aiosqlite:///{(tmp_path / 'app.db').as_posix()}",
            shop_db_path=tmp_path / "shop.db",
        ),
        vector=VectorSettings(sqlite_path=tmp_path / "vectors.db"),
        ingestion=IngestionSettings(upload_dir=tmp_path / "uploads"),
        embedding=EmbeddingSettings(preload=False),  # never load (or download) real models
        jobs=JobSettings(scheduler_enabled=False),
        hf_home=tmp_path / "hf-cache",
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    """A TestClient that runs the app lifespan."""
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def migrated_settings(settings: Settings) -> Settings:
    """Same as ``settings``, with the app database migrated to head."""
    migrate(settings.db.app_db_url)
    return settings


@pytest.fixture
def migrated_client(migrated_settings: Settings) -> Iterator[TestClient]:
    """A TestClient whose app database is migrated (so the ``demo`` tenant is seeded)."""
    with TestClient(create_app(migrated_settings)) as test_client:
        yield test_client
