"""Input and output of parsers and chunkers."""

from __future__ import annotations

from dataclasses import dataclass, field

from kbbot.domain.models.common import Metadata, freeze


@dataclass(frozen=True, slots=True, kw_only=True)
class FetchedResource:
    """Raw bytes of a web page or file, as downloaded for parsing."""

    url: str
    final_url: str
    content: bytes = field(repr=False)
    content_type: str | None = None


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
