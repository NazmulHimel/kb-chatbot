"""The embedded widget: no login, a public widget key instead."""

from __future__ import annotations

from fastapi import APIRouter

from kbbot.api.deps import ContainerDep
from kbbot.api.schemas.widget import WidgetKeyPublic, WidgetSessionIn, WidgetSessionOut
from kbbot.application.widget.widget_keys import active_widget_key

router = APIRouter(prefix="/widget", tags=["widget"])


@router.get("/keys/{public_key}", response_model=WidgetKeyPublic)
async def get_widget_key(public_key: str, container: ContainerDep) -> WidgetKeyPublic:
    """The sites that may embed the widget with this key, for `frame-ancestors`. 404 for an
    unknown or turned-off key. The sites are public anyway: they show the widget."""
    key = await active_widget_key(container.widget_keys, public_key)
    return WidgetKeyPublic(allowed_origins=list(key.allowed_origins))


@router.post("/sessions", response_model=WidgetSessionOut)
async def start_widget_session(body: WidgetSessionIn, container: ContainerDep) -> WidgetSessionOut:
    """A short-lived visitor token for the widget on an allowed site. 404 for an unknown or
    turned-off key, 403 for a site the key does not allow."""
    session = await container.start_widget_session.execute(
        body.key, origin=body.origin, visitor_id=body.visitor_id
    )
    return WidgetSessionOut.of(session)
