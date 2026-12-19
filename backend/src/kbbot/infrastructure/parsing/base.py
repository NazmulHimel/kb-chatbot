"""Shared pieces of the parsers: a sync-to-async base class and text helpers."""

from __future__ import annotations

import asyncio
import re
from abc import ABC, abstractmethod
from pathlib import PurePath
from typing import Any, ClassVar

from kbbot.domain.models import ParsedDocument, freeze

_BLANK_LINES = re.compile(r"\n{3,}")
_TRAILING_SPACE = re.compile(r"[ \t]+\n")
_HEADING = re.compile(r"^#{1,6}\s+(?P<text>.+?)\s*#*\s*$", re.MULTILINE)


def suffix(filename: str) -> str:
    """Lower-case file extension including the dot (``""`` if there is none)."""
    return PurePath(filename).suffix.lower()


def stem(filename: str) -> str:
    """File name without folders or extension, used as a fallback title."""
    return PurePath(filename).stem or filename


def decode_text(data: bytes) -> str:
    """Decode text files: UTF-8 (with or without BOM), UTF-16 with BOM, else UTF-8 lossy."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")


def clean_markdown(text: str) -> str:
    """Normalise newlines, drop trailing spaces and collapse runs of blank lines."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _TRAILING_SPACE.sub("\n", text)
    return _BLANK_LINES.sub("\n\n", text).strip()


def first_heading(markdown: str) -> str | None:
    """Text of the first Markdown heading, if any."""
    match = _HEADING.search(markdown)
    return match["text"] if match else None


def make_document(
    *,
    title: str | None,
    markdown: str,
    filename: str,
    mime: str,
    parser: str,
    **extra: Any,
) -> ParsedDocument:
    """Build a :class:`ParsedDocument` with the standard metadata keys."""
    body = clean_markdown(markdown)
    chosen = (title or "").strip() or first_heading(body) or stem(filename)
    metadata = {"filename": filename, "mime": mime, "parser": parser, **extra}
    return ParsedDocument(title=chosen, markdown=body, metadata=freeze(metadata))


class SyncParser(ABC):
    """Base for parsers whose libraries are blocking: parsing runs in a worker thread."""

    name: ClassVar[str]
    mime: ClassVar[str]
    extensions: ClassVar[frozenset[str]]
    content_types: ClassVar[frozenset[str]] = frozenset()

    def supports(self, filename: str, content_type: str | None = None) -> bool:
        """Match by extension, or by MIME type when one is given."""
        if content_type:
            media_type = content_type.split(";", 1)[0].strip().lower()
            if media_type in self.content_types:
                return True
        return suffix(filename) in self.extensions

    async def parse(
        self, data: bytes, filename: str, content_type: str | None = None
    ) -> ParsedDocument:
        """Parse in a thread so the event loop keeps serving requests."""
        return await asyncio.to_thread(self._parse, data, filename)

    @abstractmethod
    def _parse(self, data: bytes, filename: str) -> ParsedDocument:
        """Blocking parse implemented by each format."""
