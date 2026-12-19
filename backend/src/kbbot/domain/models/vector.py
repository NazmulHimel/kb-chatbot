"""Records stored in and returned from the vector store."""

from __future__ import annotations

from dataclasses import dataclass, field

from kbbot.domain.models.common import KnowledgeKind, Metadata, freeze, require


@dataclass(frozen=True, slots=True, kw_only=True)
class VectorRecord:
    """A text with its embedding. ``id`` is the chunk/answer/table/example id."""

    id: str
    tenant_id: str
    kind: KnowledgeKind
    text: str
    embedding: tuple[float, ...]
    document_id: str | None = None
    metadata: Metadata = field(default_factory=freeze)

    def __post_init__(self) -> None:
        require(len(self.embedding) > 0, "VectorRecord needs an embedding")


@dataclass(frozen=True, slots=True, kw_only=True)
class VectorHit:
    """A search result. Higher ``score`` means more relevant."""

    id: str
    kind: KnowledgeKind
    score: float
    text: str
    document_id: str | None = None
    metadata: Metadata = field(default_factory=freeze)
