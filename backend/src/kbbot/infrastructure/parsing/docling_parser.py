"""Layout-aware PDF/DOCX parsing with docling (optional ``ml`` extra).

docling understands columns, tables and reading order and can OCR scanned pages, but it
pulls in PyTorch and downloads models on first use, so it is only used when installed.
"""

from __future__ import annotations

import importlib.util
import io
import threading
from collections.abc import Callable

from kbbot.domain.models import ParsedDocument
from kbbot.infrastructure.parsing.base import SyncParser, make_document, suffix

_PDF = "application/pdf"
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_MIME_BY_SUFFIX = {".pdf": _PDF, ".docx": _DOCX}

MarkdownConverter = Callable[[bytes, str], str]
ConverterFactory = Callable[[], MarkdownConverter]


def docling_available() -> bool:
    """True when the docling package can be imported."""
    return importlib.util.find_spec("docling") is not None


def _create_docling_converter() -> MarkdownConverter:  # pragma: no cover - needs the ml extra
    from docling.datamodel.base_models import DocumentStream
    from docling.document_converter import DocumentConverter

    converter = DocumentConverter()

    def convert(data: bytes, filename: str) -> str:
        result = converter.convert(DocumentStream(name=filename, stream=io.BytesIO(data)))
        return str(result.document.export_to_markdown())

    return convert


class DoclingParser(SyncParser):
    """``.pdf`` and ``.docx`` through docling; the converter is created on first use."""

    name = "docling"
    mime = "application/octet-stream"
    extensions = frozenset({".pdf", ".docx"})
    content_types = frozenset({_PDF, _DOCX})

    def __init__(self, converter_factory: ConverterFactory = _create_docling_converter) -> None:
        self._factory = converter_factory
        self._converter: MarkdownConverter | None = None
        # One conversion at a time: docling's layout/OCR models are memory-heavy (6 GB GPU),
        # and the converter is not documented as thread-safe.
        self._lock = threading.Lock()

    def _parse(self, data: bytes, filename: str) -> ParsedDocument:
        with self._lock:
            if self._converter is None:
                self._converter = self._factory()
            markdown = self._converter(data, filename)
        return make_document(
            title=None,
            markdown=markdown,
            filename=filename,
            mime=_MIME_BY_SUFFIX.get(suffix(filename), self.mime),
            parser=self.name,
        )
