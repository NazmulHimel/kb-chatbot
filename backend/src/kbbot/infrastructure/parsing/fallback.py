"""Try a preferred parser and fall back to another when it fails or finds no text."""

from __future__ import annotations

import structlog

from kbbot.domain.models import ParsedDocument
from kbbot.domain.ports import ParserPort

log = structlog.get_logger(__name__)


class FallbackParser:
    """``primary`` (e.g. docling) first; ``secondary`` (e.g. pypdf) if it raises or is empty."""

    def __init__(self, primary: ParserPort, secondary: ParserPort) -> None:
        self._primary = primary
        self._secondary = secondary

    def supports(self, filename: str, content_type: str | None = None) -> bool:
        return self._primary.supports(filename, content_type) or self._secondary.supports(
            filename, content_type
        )

    async def parse(
        self, data: bytes, filename: str, content_type: str | None = None
    ) -> ParsedDocument:
        if self._primary.supports(filename, content_type):
            try:
                document = await self._primary.parse(data, filename, content_type)
            except Exception as exc:
                log.warning("parse.fallback", filename=filename, reason=type(exc).__name__)
            else:
                if document.markdown.strip():
                    return document
                log.warning("parse.fallback", filename=filename, reason="empty")
        return await self._secondary.parse(data, filename, content_type)
