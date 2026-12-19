"""Tenant entity."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from kbbot.domain.ids import new_id
from kbbot.domain.models.common import require, utcnow


@dataclass(frozen=True, slots=True, kw_only=True)
class Tenant:
    """A customer organisation. Every other record belongs to exactly one tenant."""

    name: str
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        require(bool(self.name.strip()), "Tenant name must not be empty")
