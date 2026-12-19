from kbbot.application.tenants.ensure_tenant import EnsureTenant
from tests.fakes import InMemoryTenantRepository


async def test_creates_missing_tenant_once() -> None:
    repo = InMemoryTenantRepository()
    use_case = EnsureTenant(repo)

    first = await use_case.execute("demo", "Demo shop")
    second = await use_case.execute("demo", "Renamed")

    assert first.id == "demo"
    assert second == first
    assert list(repo.items) == ["demo"]
