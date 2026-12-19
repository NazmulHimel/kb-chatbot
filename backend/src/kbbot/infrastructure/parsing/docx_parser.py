"""Word documents with python-docx: headings, lists and tables in reading order."""

from __future__ import annotations

import io
import re

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import ParsedDocument
from kbbot.infrastructure.parsing.base import SyncParser, make_document

_HEADING_STYLE = re.compile(r"^Heading (?P<level>[1-6])\b")


def _cell(text: str) -> str:
    return text.strip().replace("\n", " ").replace("|", "\\|")


def table_to_markdown(table: Table) -> str:
    """A Word table as a Markdown table; the first row is the header."""
    rows = [[_cell(cell.text) for cell in row.cells] for row in table.rows]
    rows = [row for row in rows if any(row)]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    lines = [
        "| " + " | ".join(rows[0]) + " |",
        "| " + " | ".join("---" for _ in range(width)) + " |",
    ]
    lines += ["| " + " | ".join(row) + " |" for row in rows[1:]]
    return "\n".join(lines)


class DocxParser(SyncParser):
    """``.docx``: ``Heading N`` styles become ``#`` headings, ``List*`` styles bullets."""

    name = "python-docx"
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    extensions = frozenset({".docx"})
    content_types = frozenset({mime})

    def _parse(self, data: bytes, filename: str) -> ParsedDocument:
        try:
            document = Document(io.BytesIO(data))
        except Exception as exc:  # zip, XML and package errors all mean "not a docx"
            raise ValidationFailed(f"{filename} is not a readable DOCX file") from exc

        title = (document.core_properties.title or "").strip() or None
        blocks: list[str] = []
        in_list = False
        for item in document.iter_inner_content():
            if isinstance(item, Table):
                in_list = False
                if markdown := table_to_markdown(item):
                    blocks.append(markdown)
                continue
            block, is_list_item, is_title = self._paragraph(item)
            if not block:
                continue
            if is_title and title is None:
                title = block
                in_list = False
                continue
            if is_title:  # a second "Title" paragraph is content, not the document title
                block = f"# {block}"
            if is_list_item and in_list:
                blocks[-1] += "\n" + block
            else:
                blocks.append(block)
            in_list = is_list_item
        return make_document(
            title=title,
            markdown="\n\n".join(blocks),
            filename=filename,
            mime=self.mime,
            parser=self.name,
        )

    @staticmethod
    def _paragraph(paragraph: Paragraph) -> tuple[str, bool, bool]:
        """Markdown for one paragraph, whether it is a list item, whether it is the title."""
        text = paragraph.text.strip()
        style = paragraph.style.name if paragraph.style is not None else ""
        style = style or ""
        if not text:
            return "", False, False
        if style == "Title":
            return text, False, True
        if heading := _HEADING_STYLE.match(style):
            return f"{'#' * int(heading['level'])} {text}", False, False
        if style.startswith("List"):
            return f"- {text}", True, False
        return text, False, False
