"""Markdown files: already the target format, only decoded and normalised."""

from __future__ import annotations

from kbbot.domain.models import ParsedDocument
from kbbot.infrastructure.parsing.base import SyncParser, decode_text, make_document


class MarkdownParser(SyncParser):
    """``.md`` / ``.markdown``; the first heading becomes the title."""

    name = "markdown"
    mime = "text/markdown"
    extensions = frozenset({".md", ".markdown"})
    content_types = frozenset({"text/markdown", "text/x-markdown"})

    def _parse(self, data: bytes, filename: str) -> ParsedDocument:
        return make_document(
            title=None,
            markdown=decode_text(data),
            filename=filename,
            mime=self.mime,
            parser=self.name,
        )
