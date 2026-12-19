import pytest
from fastapi.testclient import TestClient

from kbbot import main
from kbbot.core.config import AppSettings, Settings
from kbbot.core.container import Container, build_container
from kbbot.main import create_app, seed_demo_tenant


async def test_demo_tenant_seeded_outside_production(migrated_settings: Settings) -> None:
    container = await build_container(migrated_settings)
    try:
        await seed_demo_tenant(container)
        await seed_demo_tenant(container)  # idempotent
        tenant = await container.tenants.get("demo")
        assert tenant is not None
        assert await container.app_db_status() == "ok"
    finally:
        await container.aclose()


async def test_demo_tenant_not_seeded_in_production(migrated_settings: Settings) -> None:
    production = migrated_settings.model_copy(update={"app": AppSettings(env="production")})
    container = await build_container(production)
    try:
        await seed_demo_tenant(container)
        assert await container.tenants.get("demo") is None
    finally:
        await container.aclose()


def test_startup_failure_still_closes_container(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[bool] = []
    original_aclose = Container.aclose

    async def failing_seed(container: Container) -> None:
        raise RuntimeError("seed failed")

    async def spy_aclose(self: Container) -> None:
        closed.append(True)
        await original_aclose(self)

    monkeypatch.setattr(main, "seed_demo_tenant", failing_seed)
    monkeypatch.setattr(Container, "aclose", spy_aclose)

    with pytest.raises(RuntimeError, match="seed failed"), TestClient(create_app(settings)):
        pass
    assert closed == [True]
