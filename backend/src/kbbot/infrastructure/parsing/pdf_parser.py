"""PDF text extraction with pypdf (the light default; docling is used when installed)."""

from __future__ import annotations

import io

from pypdf import PdfReader

from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import ParsedDocument
from kbbot.infrastructure.parsing.base import SyncParser, make_document


class PypdfParser(SyncParser):
    """``.pdf`` via pypdf: text layer only (scanned PDFs need docling's OCR)."""

    name = "pypdf"
    mime = "application/pdf"
    extensions = frozenset({".pdf"})
    content_types = frozenset({"application/pdf"})

    def _parse(self, data: bytes, filename: str) -> ParsedDocument:
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted and not reader.decrypt(""):
                raise ValidationFailed(f"{filename} is password-protected")
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            title = reader.metadata.title if reader.metadata else None
        except ValidationFailed:
            raise
        except Exception as exc:  # pypdf raises many types for damaged or exotic files
            raise ValidationFailed(f"{filename} is not a readable PDF") from exc
        return make_document(
            title=title,
            markdown="\n\n".join(p for p in pages if p),
            filename=filename,
            mime=self.mime,
            parser=self.name,
            pages=len(pages),
        )
