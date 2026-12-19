"""CSV tables: one self-contained paragraph per row, so each row retrieves on its own."""

from __future__ import annotations

import csv
import io
from itertools import zip_longest

from kbbot.domain.models import ParsedDocument
from kbbot.infrastructure.parsing.base import SyncParser, decode_text, make_document, stem

_SNIFF_BYTES = 4096


class CsvParser(SyncParser):
    """``.csv``: delimiter is sniffed (``,`` ``;`` tab ``|``); the first row is the header.

    Each data row becomes ``Row N: column: value; column: value`` so a chunk that holds the
    row still says what every value means.
    """

    name = "csv"
    mime = "text/csv"
    extensions = frozenset({".csv"})
    content_types = frozenset({"text/csv"})

    def _parse(self, data: bytes, filename: str) -> ParsedDocument:
        text = decode_text(data)
        try:
            dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(
                text[:_SNIFF_BYTES], delimiters=",;\t|"
            )
        except csv.Error:
            dialect = csv.excel
        rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
        if not rows:
            return make_document(
                title=stem(filename),
                markdown="",
                filename=filename,
                mime=self.mime,
                parser=self.name,
            )
        header = [h.strip() or f"column_{i + 1}" for i, h in enumerate(rows[0])]
        paragraphs = [f"Columns: {', '.join(header)}"]
        for number, row in enumerate(rows[1:], start=1):
            pairs = [
                f"{name or f'column_{i + 1}'}: {value.strip()}"
                for i, (name, value) in enumerate(zip_longest(header, row, fillvalue=""))
                if value.strip()
            ]
            if pairs:
                paragraphs.append(f"Row {number}: " + "; ".join(pairs))
        return make_document(
            title=stem(filename),
            markdown="\n\n".join(paragraphs),
            filename=filename,
            mime=self.mime,
            parser=self.name,
            rows=len(rows) - 1,
            columns=tuple(header),
        )
