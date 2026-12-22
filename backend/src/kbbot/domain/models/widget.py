"""Widget keys: which websites may embed the chat, and what their visitors may ask.

The public key is in the embedding page's HTML, so it is no secret. What it allows is decided
here: the chat only answers in a frame on one of ``allowed_origins`` (the browser enforces this
through ``frame-ancestors``), and its visitors get answers from documents only unless
``allow_shop_data`` is set (design decision 4). A script outside a browser can still use a
public key; only rate limits slow it down.
"""

from __future__ import annotations

import ipaddress
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

from kbbot.core.errors import ValidationFailed
from kbbot.domain.ids import new_id
from kbbot.domain.models.common import require, utcnow

PUBLIC_KEY_PREFIX = "wk_"
MAX_ORIGINS = 20
MAX_NAME_LENGTH = 100
_PUBLIC_KEY = re.compile(r"^wk_[A-Za-z0-9_-]{16,64}$")
_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")
_DEFAULT_PORTS = {"http": 80, "https": 443}
_ORIGIN_HINT = "An allowed site is a scheme, host and port only, like https://shop.example"


def new_public_key() -> str:
    """``wk_`` and 24 random characters."""
    return PUBLIC_KEY_PREFIX + secrets.token_urlsafe(18)


def is_public_key(value: str) -> bool:
    return bool(_PUBLIC_KEY.fullmatch(value))


def normalize_origin(value: str) -> str:
    """``https://Shop.Example:443/`` becomes ``https://shop.example``, the form browsers send.

    Only ``http`` and ``https``, no path, query, user or wildcard.
    """
    text = value.strip()
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as exc:
        raise ValidationFailed(_ORIGIN_HINT) from exc
    scheme, host = parts.scheme.lower(), parts.hostname or ""
    require(scheme in _DEFAULT_PORTS and bool(host), _ORIGIN_HINT)
    require(parts.path in ("", "/") and not parts.query and not parts.fragment, _ORIGIN_HINT)
    require(parts.username is None and parts.password is None and "#" not in text, _ORIGIN_HINT)
    if ":" in host:
        try:
            host = f"[{ipaddress.IPv6Address(host).compressed}]"
        except ValueError as exc:
            raise ValidationFailed(_ORIGIN_HINT) from exc
    else:
        require(bool(_HOST.fullmatch(host)), _ORIGIN_HINT)
    if port is not None and port != _DEFAULT_PORTS[scheme]:
        host = f"{host}:{port}"
    return f"{scheme}://{host}"


@dataclass(frozen=True, slots=True, kw_only=True)
class WidgetKey:
    """One embedding of the chat for a tenant, such as its shop's website."""

    tenant_id: str
    name: str
    allowed_origins: tuple[str, ...]
    allow_shop_data: bool = False
    active: bool = True
    public_key: str = field(default_factory=new_public_key)
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        require(
            0 < len(self.name) <= MAX_NAME_LENGTH and self.name == self.name.strip(),
            f"A widget key needs a name of 1 to {MAX_NAME_LENGTH} characters",
        )
        require(is_public_key(self.public_key), "Not a widget key")
        require(
            0 < len(self.allowed_origins) <= MAX_ORIGINS,
            f"A widget key needs 1 to {MAX_ORIGINS} allowed sites",
        )
        require(
            all(normalize_origin(origin) == origin for origin in self.allowed_origins),
            _ORIGIN_HINT,
        )
        require(
            len(set(self.allowed_origins)) == len(self.allowed_origins),
            "An allowed site is listed twice",
        )

    def allows(self, origin: str) -> bool:
        """Whether a page on ``origin`` may use this key now."""
        return self.active and origin in self.allowed_origins
