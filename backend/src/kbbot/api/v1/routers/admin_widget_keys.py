"""Admin: the widget keys that let other websites embed the chat."""

from __future__ import annotations

from fastapi import APIRouter, status

from kbbot.api.deps import ContainerDep, TenantDep
from kbbot.api.schemas.widget import WidgetKeyIn, WidgetKeyList, WidgetKeyOut, WidgetKeyPatch

router = APIRouter(prefix="/admin/widget-keys", tags=["admin: widget"])


@router.get("", response_model=WidgetKeyList)
async def list_widget_keys(container: ContainerDep, tenant_id: TenantDep) -> WidgetKeyList:
    """The tenant's widget keys, newest first, turned-off ones included."""
    keys = await container.widget_keys.list(tenant_id)
    return WidgetKeyList(items=[WidgetKeyOut.of(key) for key in keys])


@router.post("", status_code=status.HTTP_201_CREATED, response_model=WidgetKeyOut)
async def create_widget_key(
    body: WidgetKeyIn, container: ContainerDep, tenant_id: TenantDep
) -> WidgetKeyOut:
    """A new key. Visitors get answers from documents only unless `allow_shop_data` is true;
    turn that on only for internal sites. 422 for a site that is not like
    `https://shop.example`."""
    key = await container.create_widget_key.execute(
        tenant_id,
        name=body.name,
        allowed_origins=body.allowed_origins,
        allow_shop_data=body.allow_shop_data,
    )
    return WidgetKeyOut.of(key)


@router.patch("/{key_id}", response_model=WidgetKeyOut)
async def update_widget_key(
    key_id: str, body: WidgetKeyPatch, container: ContainerDep, tenant_id: TenantDep
) -> WidgetKeyOut:
    """Change a key; `active: false` turns it off. Visitor tokens it gave out stay valid until
    they expire. 404 for a key of another tenant, 409 if it is not the version in
    `updated_at`."""
    key = await container.update_widget_key.execute(
        tenant_id,
        key_id,
        name=body.name,
        allowed_origins=body.allowed_origins,
        allow_shop_data=body.allow_shop_data,
        active=body.active,
        seen=body.updated_at,
    )
    return WidgetKeyOut.of(key)
