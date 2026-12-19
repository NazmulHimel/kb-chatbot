"""Get-or-create a tenant (used to seed the demo tenant at start-up)."""

from __future__ import annotations

from kbbot.domain.models import Tenant
from kbbot.domain.ports import TenantRepository


class EnsureTenant:
    """Return the tenant with ``tenant_id``, creating it if it does not exist yet."""

    def __init__(self, tenants: TenantRepository) -> None:
        self._tenants = tenants

    async def execute(self, tenant_id: str, name: str) -> Tenant:
        """Idempotent: calling it again returns the stored tenant unchanged."""
        existing = await self._tenants.get(tenant_id)
        if existing is not None:
            return existing
        tenant = Tenant(id=tenant_id, name=name)
        await self._tenants.add(tenant)
        return tenant
