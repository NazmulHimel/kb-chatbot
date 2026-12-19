"""One ParserPort that dispatches to the parser for each file type."""

from __future__ import annotations

from collections.abc import Sequence

from kbbot.core.errors import ValidationFailed
from kbbot.core.logging import log_step
from kbbot.domain.models import ParsedDocument
from kbbot.domain.ports import ParserPort
from kbbot.infrastructure.parsing.base import suffix


class ParserRegistry:
    """Picks the first parser that supports a file; rejects unknown types and empty output."""

    def __init__(self, parsers: Sequence[ParserPort]) -> None:
        self._parsers = list(parsers)

    def supports(self, filename: str, content_type: str | None = None) -> bool:
        return any(p.supports(filename, content_type) for p in self._parsers)

    async def parse(
        self, data: bytes, filename: str, content_type: str | None = None
    ) -> ParsedDocument:
        parser = next((p for p in self._parsers if p.supports(filename, content_type)), None)
        if parser is None:
            kind = content_type or suffix(filename) or filename
            raise ValidationFailed(f"Unsupported file type: {kind}")
        if not data:
            raise ValidationFailed(f"{filename} is empty")
        with log_step("parse", parser=type(parser).__name__, bytes=len(data)):
            document = await parser.parse(data, filename, content_type)
        if not document.markdown.strip():
            raise ValidationFailed(f"No text could be extracted from {filename}")
        return document
