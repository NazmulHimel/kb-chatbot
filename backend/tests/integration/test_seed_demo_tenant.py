from kbbot.core.config import AppSettings, Settings
from kbbot.core.container import build_container
from kbbot.main import seed_demo_tenant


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
