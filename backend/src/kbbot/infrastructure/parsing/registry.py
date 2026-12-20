"""One ParserPort that dispatches to the parser for each file type."""

from __future__ import annotations

from collections.abc import Sequence

from kbbot.core.errors import ValidationFailed
from kbbot.core.logging import log_step
from kbbot.domain.models import ParsedDocument
from kbbot.domain.ports import ParserPort
from kbbot.infrastructure.parsing.base import suffix


class ParserRegistry:
    """Picks the parser for a file; rejects unknown types and empty output.

    A known file extension wins over the declared content type: browsers label uploads
    loosely (``.csv`` as ``text/plain``), so the type only decides when the name has no
    known extension, as for a web page at ``/help/shipping``.
    """

    def __init__(self, parsers: Sequence[ParserPort]) -> None:
        self._parsers = list(parsers)

    def supports(self, filename: str, content_type: str | None = None) -> bool:
        return self._pick(filename, content_type) is not None

    def _pick(self, filename: str, content_type: str | None) -> ParserPort | None:
        by_extension = next((p for p in self._parsers if p.supports(filename, None)), None)
        if by_extension is not None or not content_type:
            return by_extension
        return next((p for p in self._parsers if p.supports(filename, content_type)), None)

    async def parse(
        self, data: bytes, filename: str, content_type: str | None = None
    ) -> ParsedDocument:
        parser = self._pick(filename, content_type)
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
