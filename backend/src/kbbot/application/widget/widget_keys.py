"""Manage widget keys (admin), and turn a key into a visitor token (the widget itself)."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

import structlog

from kbbot.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from kbbot.domain.models import Principal, UserRole, WidgetKey, normalize_origin
from kbbot.domain.models.widget import is_public_key
from kbbot.domain.ports import AccessTokenPort, ClockPort, WidgetKeyRepository

log = structlog.get_logger(__name__)

# An unknown key and a turned-off one look the same to the embedding page.
UNKNOWN_KEY = "Unknown widget key"
VISITOR_PREFIX = "visitor:"


def normalize_origins(origins: Iterable[str]) -> tuple[str, ...]:
    """Each site in the form browsers send it, once, in the order given."""
    return tuple(dict.fromkeys(normalize_origin(origin) for origin in origins))


class CreateWidgetKey:
    """A new key for a tenant's website; shop data stays off unless asked for."""

    def __init__(self, keys: WidgetKeyRepository, clock: ClockPort) -> None:
        self._keys = keys
        self._clock = clock

    async def execute(
        self,
        tenant_id: str,
        *,
        name: str,
        allowed_origins: Iterable[str],
        allow_shop_data: bool = False,
    ) -> WidgetKey:
        now = self._clock.now()
        key = WidgetKey(
            tenant_id=tenant_id,
            name=name.strip(),
            allowed_origins=normalize_origins(allowed_origins),
            allow_shop_data=allow_shop_data,
            created_at=now,
            updated_at=now,
        )
        await self._keys.add(key)
        log.info("widget_key.created", widget_key_id=key.id, shop_data=allow_shop_data)
        return key


class UpdateWidgetKey:
    """Change a key: its name, sites, shop data, or turn it off. Visitor tokens it already
    gave out stay valid until they expire (30 minutes by default).

    ``seen`` is the ``updated_at`` the admin has read. If the key has changed since, nothing
    happens and :class:`Conflict` is raised: an old form must not bring back a removed site."""

    def __init__(self, keys: WidgetKeyRepository, clock: ClockPort) -> None:
        self._keys = keys
        self._clock = clock

    async def execute(
        self,
        tenant_id: str,
        key_id: str,
        *,
        name: str | None = None,
        allowed_origins: Iterable[str] | None = None,
        allow_shop_data: bool | None = None,
        active: bool | None = None,
        seen: datetime | None = None,
    ) -> WidgetKey:
        key = await self._keys.get(tenant_id, key_id)
        if key is None:
            raise NotFound("Widget key not found")
        if seen is not None and seen != key.updated_at:
            raise Conflict("The widget key has changed since you read it. Please check it again.")
        changes: dict[str, object] = {"updated_at": self._clock.now()}
        if name is not None:
            changes["name"] = name.strip()
        if allowed_origins is not None:
            changes["allowed_origins"] = normalize_origins(allowed_origins)
        if allow_shop_data is not None:
            changes["allow_shop_data"] = allow_shop_data
        if active is not None:
            changes["active"] = active
        updated = dataclasses.replace(key, **changes)  # type: ignore[arg-type]
        await self._keys.save(updated)
        log.info("widget_key.updated", widget_key_id=key.id, fields=sorted(changes))
        return updated


async def active_widget_key(keys: WidgetKeyRepository, public_key: str) -> WidgetKey:
    """The active key with this public key; ``NotFound`` for an unknown or turned-off one."""
    key = await keys.get_by_public_key(public_key) if is_public_key(public_key) else None
    if key is None or not key.active:
        raise NotFound(UNKNOWN_KEY)
    return key


@dataclass(frozen=True, slots=True)
class WidgetSession:
    """A visitor token and what it allows."""

    access_token: str = dataclasses.field(repr=False)
    expires_at: datetime
    allow_shop_data: bool


class StartWidgetSession:
    """A visitor token for the widget on an allowed site.

    The visitor id is the random id the widget keeps in its own storage, so a visitor finds
    their conversations again; it becomes ``visitor:<id>``, which no login's id can be. The
    site the widget says it is embedded in must be allowed. That claim comes from the page, so
    the real lock is the browser's: the widget page may only be framed by allowed sites.
    """

    def __init__(
        self,
        keys: WidgetKeyRepository,
        access_tokens: AccessTokenPort,
        clock: ClockPort,
        *,
        lifetime: timedelta,
    ) -> None:
        self._keys = keys
        self._tokens = access_tokens
        self._clock = clock
        self._lifetime = lifetime

    async def execute(self, public_key: str, *, origin: str, visitor_id: str) -> WidgetSession:
        try:
            visitor = str(uuid.UUID(visitor_id))
        except ValueError as exc:
            raise ValidationFailed("The visitor id must be a UUID") from exc
        key = await active_widget_key(self._keys, public_key)
        try:
            site = normalize_origin(origin)
        except ValidationFailed:
            site = None
        if site is None or not key.allows(site):
            log.warning("widget.origin_refused", widget_key_id=key.id, origin=origin[:200])
            raise Forbidden("This site may not use this widget key")

        principal = Principal(
            tenant_id=key.tenant_id,
            user_id=VISITOR_PREFIX + visitor,
            role=UserRole.USER,
            widget_key_id=key.id,
            shop_data=key.allow_shop_data,
        )
        now = self._clock.now()
        token = self._tokens.issue(principal, now, lifetime=self._lifetime)
        return WidgetSession(
            access_token=token,
            expires_at=now + self._lifetime,
            allow_shop_data=key.allow_shop_data,
        )
