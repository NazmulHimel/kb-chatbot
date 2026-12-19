"""Documents, chunks and retrieval results."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from kbbot.domain.ids import new_id
from kbbot.domain.models.common import KnowledgeKind, Metadata, freeze, require, utcnow


@dataclass(frozen=True, slots=True, kw_only=True)
class Document:
    """One ingested document. ``content_hash`` lets re-sync skip unchanged content."""

    tenant_id: str
    source_id: str
    title: str
    uri: str
    content_hash: str
    metadata: Metadata = field(default_factory=freeze)
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        require(bool(self.content_hash), "Document content_hash must not be empty")


@dataclass(frozen=True, slots=True, kw_only=True)
class Chunk:
    """A retrievable piece of a document."""

    tenant_id: str
    document_id: str
    text: str
    position: int
    metadata: Metadata = field(default_factory=freeze)
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        require(self.position >= 0, "Chunk position must be >= 0")
        require(bool(self.text.strip()), "Chunk text must not be empty")


@dataclass(frozen=True, slots=True, kw_only=True)
class RetrievedChunk:
    """A chunk (or other knowledge item) returned by retrieval, with its score."""

    chunk: Chunk
    score: float
    kind: KnowledgeKind = KnowledgeKind.CHUNK
    from_verified: bool = False
    title: str | None = None
    uri: str | None = None
