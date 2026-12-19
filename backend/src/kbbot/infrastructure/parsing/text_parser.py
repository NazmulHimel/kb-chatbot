"""Plain-text files."""

from __future__ import annotations

from kbbot.domain.models import ParsedDocument
from kbbot.infrastructure.parsing.base import SyncParser, decode_text, make_document, stem


class TextParser(SyncParser):
    """``.txt``; the file name becomes the title."""

    name = "text"
    mime = "text/plain"
    extensions = frozenset({".txt"})
    content_types = frozenset({"text/plain"})

    def _parse(self, data: bytes, filename: str) -> ParsedDocument:
        return make_document(
            title=stem(filename),
            markdown=decode_text(data),
            filename=filename,
            mime=self.mime,
            parser=self.name,
        )
