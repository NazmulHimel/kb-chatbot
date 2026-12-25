"""Schemas for widget keys (admin) and visitor sessions (the widget)."""

from __future__ import annotations

from datetime import datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from kbbot.application.widget.widget_keys import WidgetSession
from kbbot.domain.models import WidgetKey
from kbbot.domain.models.widget import MAX_NAME_LENGTH, MAX_ORIGINS

Origins = list[str]


class WidgetKeyIn(BaseModel):
    """A new widget key. Sites are written like `https://shop.example`, without a path."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    allowed_origins: Origins = Field(min_length=1, max_length=MAX_ORIGINS)
    allow_shop_data: bool = False


class WidgetKeyPatch(BaseModel):
    """Only the fields given change. `active: false` turns the key off."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_LENGTH)
    allowed_origins: Origins | None = Field(default=None, min_length=1, max_length=MAX_ORIGINS)
    allow_shop_data: bool | None = None
    active: bool | None = None
    updated_at: AwareDatetime | None = Field(
        default=None,
        description="The `updated_at` you have read; 409 if the key has changed since",
    )


class WidgetKeyOut(BaseModel):
    """A widget key. `public_key` goes into the embedding page as `data-key`."""

    id: str
    name: str
    public_key: str
    allowed_origins: Origins
    allow_shop_data: bool
    active: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, key: WidgetKey) -> WidgetKeyOut:
        return cls(
            id=key.id,
            name=key.name,
            public_key=key.public_key,
            allowed_origins=list(key.allowed_origins),
            allow_shop_data=key.allow_shop_data,
            active=key.active,
            created_at=key.created_at,
            updated_at=key.updated_at,
        )


class WidgetKeyList(BaseModel):
    items: list[WidgetKeyOut]


class WidgetKeyPublic(BaseModel):
    """What the chat's own server needs to let the widget be framed: the allowed sites."""

    allowed_origins: Origins


class WidgetSessionIn(BaseModel):
    """The widget's key, the site it is embedded in, and the visitor's own random id."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=80)
    origin: str = Field(min_length=1, max_length=300)
    visitor_id: str = Field(min_length=1, max_length=64)


class WidgetSessionOut(BaseModel):
    """A visitor token: send it as `Authorization: Bearer …`; ask again when it expires."""

    access_token: str
    expires_at: datetime
    allow_shop_data: bool

    @classmethod
    def of(cls, session: WidgetSession) -> WidgetSessionOut:
        return cls(
            access_token=session.access_token,
            expires_at=session.expires_at,
            allow_shop_data=session.allow_shop_data,
        )
