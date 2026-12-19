"""Conversations, messages and citations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from kbbot.domain.ids import new_id
from kbbot.domain.models.common import Metadata, freeze, require, utcnow


class Role(StrEnum):
    """Author of a chat message."""

    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True, kw_only=True)
class Citation:
    """Evidence behind an answer: a document chunk or an SQL query."""

    index: int
    title: str
    uri: str | None = None
    chunk_id: str | None = None
    snippet: str | None = None

    def __post_init__(self) -> None:
        require(self.index >= 1, "Citation index starts at 1")


@dataclass(frozen=True, slots=True, kw_only=True)
class Conversation:
    """A chat session of one user within a tenant."""

    tenant_id: str
    user_id: str | None = None
    title: str | None = None
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass(frozen=True, slots=True, kw_only=True)
class Message:
    """One turn of a conversation. ``metadata`` holds route, SQL, timings and token usage."""

    tenant_id: str
    conversation_id: str
    role: Role
    content: str
    citations: tuple[Citation, ...] = ()
    metadata: Metadata = field(default_factory=freeze)
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
