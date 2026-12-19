"""Shared value objects and helpers for domain models."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from kbbot.core.errors import ValidationFailed

Metadata = MappingProxyType[str, Any]


def utcnow() -> datetime:
    """Timezone-aware current time in UTC."""
    return datetime.now(UTC)


def freeze(metadata: dict[str, Any] | None = None) -> Metadata:
    """Return a read-only view of ``metadata`` so frozen entities stay immutable."""
    return MappingProxyType(dict(metadata or {}))


def require(condition: bool, message: str) -> None:
    """Raise :class:`ValidationFailed` when an entity invariant does not hold."""
    if not condition:
        raise ValidationFailed(message)


class KnowledgeKind(StrEnum):
    """What a row in the vector store represents."""

    CHUNK = "chunk"
    VERIFIED_ANSWER = "verified_answer"
    SCHEMA = "schema"
    SQL_EXAMPLE = "sql_example"


class ReviewStatus(StrEnum):
    """Human-review state of learned knowledge."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
