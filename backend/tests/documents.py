"""Build small PDF and DOCX files in memory for parser tests (no binary fixtures in git)."""

from __future__ import annotations

import io
from collections.abc import Sequence

from docx import Document


def _pdf_string(text: str) -> str:
    return "(" + text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def make_pdf(pages: Sequence[Sequence[str]], *, title: str | None = None) -> bytes:
    """A valid PDF with one text line per entry (Helvetica, so ASCII text only)."""
    page_count = len(pages)
    # Object ids: 1 catalog, 2 page tree, 3 font, then (page, content) pairs, then info.
    page_ids = [4 + 2 * i for i in range(page_count)]
    kids = " ".join(f"{p} 0 R" for p in page_ids)
    objects: dict[int, str] = {
        1: "<< /Type /Catalog /Pages 2 0 R >>",
        2: f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>",
        3: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    for page_id, lines in zip(page_ids, pages, strict=True):
        content = "BT /F1 12 Tf 14 TL 72 720 Td "
        content += " ".join(f"{_pdf_string(line)} Tj T*" for line in lines) + " ET"
        objects[page_id] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]"
            f" /Contents {page_id + 1} 0 R /Resources << /Font << /F1 3 0 R >> >> >>"
        )
        objects[page_id + 1] = f"<< /Length {len(content)} >>\nstream\n{content}\nendstream"
    info_id = None
    if title is not None:
        info_id = 4 + 2 * page_count
        objects[info_id] = f"<< /Title {_pdf_string(title)} >>"

    out = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for obj_id in sorted(objects):
        offsets[obj_id] = len(out)
        out += f"{obj_id} 0 obj\n{objects[obj_id]}\nendobj\n".encode("latin-1")
    xref = len(out)
    size = max(objects) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for obj_id in range(1, size):
        out += f"{offsets[obj_id]:010d} 00000 n \n".encode()
    info = f" /Info {info_id} 0 R" if info_id else ""
    out += f"trailer\n<< /Size {size} /Root 1 0 R{info} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def make_docx(*, core_title: str | None = None) -> bytes:
    """A DOCX with a title, headings, a bullet list, a table and Bangla text."""
    document = Document()
    if core_title:
        document.core_properties.title = core_title
    document.add_paragraph("Return Policy", style="Title")
    document.add_heading("Eligibility", level=1)
    document.add_paragraph("Items can be returned within 7 days.")
    document.add_paragraph("Unused items only", style="List Bullet")
    document.add_paragraph("Original packaging", style="List Bullet")
    document.add_heading("Refund times", level=2)
    table = document.add_table(rows=3, cols=2)
    for row, (method, days) in enumerate(
        [("Method", "Days"), ("bKash", "3"), ("Card | Visa", "7")]
    ):
        table.cell(row, 0).text = method
        table.cell(row, 1).text = days
    document.add_paragraph("")
    document.add_paragraph("ফেরত দিতে ৭ দিন সময় লাগে।")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
