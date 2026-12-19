"""Output of parsers and chunkers."""

from __future__ import annotations

from dataclasses import dataclass, field

from kbbot.domain.models.common import Metadata, freeze


@dataclass(frozen=True, slots=True, kw_only=True)
class ParsedDocument:
    """A file or page converted to clean Markdown."""

    title: str
    markdown: str
    metadata: Metadata = field(default_factory=freeze)


@dataclass(frozen=True, slots=True, kw_only=True)
class TextChunk:
    """A chunk produced by a chunker, before it becomes a stored :class:`Chunk`."""

    text: str
    position: int
    metadata: Metadata = field(default_factory=freeze)
