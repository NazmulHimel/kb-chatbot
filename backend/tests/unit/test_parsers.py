import pytest

from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import ParsedDocument, freeze
from kbbot.infrastructure.parsing.base import clean_markdown, decode_text, first_heading
from kbbot.infrastructure.parsing.csv_parser import CsvParser
from kbbot.infrastructure.parsing.docling_parser import DoclingParser
from kbbot.infrastructure.parsing.docx_parser import DocxParser
from kbbot.infrastructure.parsing.fallback import FallbackParser
from kbbot.infrastructure.parsing.html_parser import HtmlParser
from kbbot.infrastructure.parsing.markdown_parser import MarkdownParser
from kbbot.infrastructure.parsing.pdf_parser import PypdfParser
from kbbot.infrastructure.parsing.registry import ParserRegistry
from kbbot.infrastructure.parsing.text_parser import TextParser
from tests.documents import make_docx, make_pdf

# --------------------------------------------------------------------------- helpers


def test_decode_text_handles_boms_and_bad_bytes() -> None:
    assert decode_text("\ufeffহ্যালো".encode()) == "হ্যালো"
    assert decode_text("hi".encode("utf-16")) == "hi"
    assert decode_text(b"caf\xe9") == "caf\ufffd"


def test_clean_markdown_normalises_whitespace() -> None:
    assert clean_markdown("a  \r\n\r\n\r\n\r\nb\t\n") == "a\n\nb"


def test_first_heading() -> None:
    assert first_heading("intro\n\n## Shipping ##\ntext") == "Shipping"
    assert first_heading("no heading") is None


# --------------------------------------------------------------------------- text formats


async def test_markdown_title_from_first_heading() -> None:
    doc = await MarkdownParser().parse("# শিপিং নীতি\n\nঢাকায় ২ দিন।".encode(), "ship.md")
    assert doc.title == "শিপিং নীতি"
    assert "ঢাকায় ২ দিন।" in doc.markdown
    assert doc.metadata["parser"] == "markdown"
    assert doc.metadata["filename"] == "ship.md"


async def test_text_title_is_file_name() -> None:
    doc = await TextParser().parse(b"Line one.\n\n\n\nLine two.", "notes/faq.txt")
    assert doc.title == "faq"
    assert doc.markdown == "Line one.\n\nLine two."
    assert doc.metadata["mime"] == "text/plain"


async def test_html_keeps_main_content_and_drops_chrome() -> None:
    html = b"""<html><head><title>Help: Returns</title><style>p{}</style></head>
    <body>
      <header>Site menu</header><nav>Home | Shop</nav>
      <main>
        <article><header><h1>Returns</h1></header>
          <p>Return within <a href="/x">7 days</a>.</p>
          <ul><li>Unused</li><li>Boxed</li></ul>
          <script>track()</script>
        </article>
      </main>
      <footer>Copyright</footer>
    </body></html>"""
    doc = await HtmlParser().parse(html, "returns.html")

    assert doc.title == "Help: Returns"
    assert "# Returns" in doc.markdown
    assert "Return within 7 days." in doc.markdown
    assert "- Unused" in doc.markdown
    for chrome in ("Site menu", "Home | Shop", "Copyright", "track()", "/x"):
        assert chrome not in doc.markdown


async def test_html_page_wrapped_in_form_keeps_content() -> None:
    # ASP.NET WebForms wraps the whole page in a <form>; only form controls are dropped.
    html = b"""<body><form id="form1"><h1>Shipping</h1><p>Dhaka 2 days.</p>
    <input name="q"><button>Search</button></form></body>"""
    doc = await HtmlParser().parse(html, "ship.html")
    assert doc.markdown == "# Shipping\n\nDhaka 2 days."


async def test_html_honours_meta_charset() -> None:
    # \u2013 (en dash) and \u20ac (euro) are single bytes only in windows-1252.
    html = '<html><head><meta charset="windows-1252"></head><body><p>Café \u2013 5\u20ac</p></body>'
    doc = await HtmlParser().parse(html.encode("cp1252"), "cafe.html")
    assert doc.markdown == "Café \u2013 5\u20ac"


async def test_html_utf8_bangla_without_meta() -> None:
    doc = await HtmlParser().parse("<p>অর্ডার ট্র্যাক করুন।</p>".encode(), "bn.html")
    assert doc.markdown == "অর্ডার ট্র্যাক করুন।"


async def test_html_without_title_uses_first_heading() -> None:
    doc = await HtmlParser().parse(b"<body><h2>Delivery</h2><p>Fast.</p></body>", "p.html")
    assert doc.title == "Delivery"


async def test_csv_rows_carry_column_names() -> None:
    data = b"name;price_bdt;note\nRice 5kg;850;\nTea;;organic\n\n;;\n"
    doc = await CsvParser().parse(data, "products.csv")

    assert doc.title == "products"
    assert doc.markdown.splitlines()[0] == "Columns: name, price_bdt, note"
    assert "Row 1: name: Rice 5kg; price_bdt: 850" in doc.markdown
    assert "Row 2: name: Tea; note: organic" in doc.markdown
    assert doc.metadata["rows"] == 2
    assert doc.metadata["columns"] == ("name", "price_bdt", "note")


async def test_csv_extra_cells_and_blank_headers_get_names() -> None:
    doc = await CsvParser().parse(b"a,\n1,2,3\n", "x.csv")
    assert "Row 1: a: 1; column_2: 2; column_3: 3" in doc.markdown


async def test_empty_csv_yields_no_text() -> None:
    doc = await CsvParser().parse(b"\n\n", "empty.csv")
    assert doc.markdown == ""


# --------------------------------------------------------------------------- binary formats


async def test_pdf_extracts_text_pages_and_title() -> None:
    data = make_pdf([["Shipping policy", "Dhaka: 2 days"], ["Outside Dhaka: 5 days"]], title="Ship")
    doc = await PypdfParser().parse(data, "ship.pdf")

    assert doc.title == "Ship"
    assert "Dhaka: 2 days" in doc.markdown
    assert "Outside Dhaka: 5 days" in doc.markdown
    assert doc.metadata["pages"] == 2


@pytest.mark.parametrize(
    "junk", ["Microsoft Word - policy_v3.docx", "untitled", "Document1", "scan_0042.pdf", "  "]
)
async def test_pdf_placeholder_titles_are_ignored(junk: str) -> None:
    doc = await PypdfParser().parse(make_pdf([["Return policy"]], title=junk), "returns.pdf")
    assert doc.title == "returns"


async def test_pdf_without_metadata_title_uses_file_name() -> None:
    doc = await PypdfParser().parse(make_pdf([["Hello"]]), "guide.pdf")
    assert doc.title == "guide"


async def test_password_protected_pdf_is_rejected() -> None:
    import io

    from pypdf import PdfWriter

    writer = PdfWriter(clone_from=io.BytesIO(make_pdf([["Secret"]])))
    writer.encrypt(user_password="secret", algorithm="RC4-128")
    buffer = io.BytesIO()
    writer.write(buffer)

    with pytest.raises(ValidationFailed, match="password-protected"):
        await PypdfParser().parse(buffer.getvalue(), "locked.pdf")


async def test_broken_pdf_is_a_validation_error() -> None:
    with pytest.raises(ValidationFailed, match="not a readable PDF"):
        await PypdfParser().parse(b"%PDF-1.4 garbage", "bad.pdf")


async def test_docx_structure_becomes_markdown() -> None:
    doc = await DocxParser().parse(make_docx(), "policy.docx")
    md = doc.markdown

    assert doc.title == "Return Policy"
    assert "Return Policy" not in md  # the Title paragraph is the title, not body text
    assert "# Eligibility" in md
    assert "## Refund times" in md
    assert "- Unused items only\n- Original packaging" in md
    assert "| Method | Days |\n| --- | --- |\n| bKash | 3 |\n| Card \\| Visa | 7 |" in md
    assert "ফেরত দিতে ৭ দিন সময় লাগে।" in md
    assert md.index("# Eligibility") < md.index("| Method") < md.index("ফেরত")


async def test_docx_second_title_paragraph_is_kept_as_heading() -> None:
    import io

    from docx import Document

    document = Document()
    document.add_paragraph("Policy", style="Title")
    document.add_paragraph("Section A", style="Title")
    document.add_paragraph("Body")
    buffer = io.BytesIO()
    document.save(buffer)

    doc = await DocxParser().parse(buffer.getvalue(), "t.docx")
    assert doc.title == "Policy"
    assert doc.markdown == "# Section A\n\nBody"


async def test_docx_core_title_wins() -> None:
    doc = await DocxParser().parse(make_docx(core_title="Returns v2"), "policy.docx")
    assert doc.title == "Returns v2"


async def test_broken_docx_is_a_validation_error() -> None:
    with pytest.raises(ValidationFailed, match="not a readable DOCX"):
        await DocxParser().parse(b"not a zip", "bad.docx")


async def test_docling_parser_uses_converter_lazily() -> None:
    created: list[int] = []

    def factory() -> object:
        created.append(1)
        return lambda data, filename: f"# From docling\n\n{filename}: {len(data)} bytes"

    parser = DoclingParser(converter_factory=factory)  # type: ignore[arg-type]
    assert created == []
    doc = await parser.parse(b"abc", "scan.pdf")
    await parser.parse(b"abcd", "scan2.docx")

    assert created == [1]
    assert doc.title == "From docling"
    assert doc.markdown.endswith("scan.pdf: 3 bytes")
    assert doc.metadata["mime"] == "application/pdf"
    assert parser.supports("x.PDF")
    assert not parser.supports("x.txt")


# --------------------------------------------------------------------------- composition


class _ScriptedParser:
    def __init__(self, result: ParsedDocument | Exception, exts: tuple[str, ...]) -> None:
        self.result = result
        self.exts = exts
        self.calls = 0

    def supports(self, filename: str, content_type: str | None = None) -> bool:
        return filename.endswith(self.exts)

    async def parse(
        self, data: bytes, filename: str, content_type: str | None = None
    ) -> ParsedDocument:
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _doc(markdown: str) -> ParsedDocument:
    return ParsedDocument(title="t", markdown=markdown, metadata=freeze())


@pytest.mark.parametrize(
    "primary_result", [RuntimeError("docling crashed"), _doc("   ")], ids=["raises", "empty"]
)
async def test_fallback_uses_secondary(primary_result: ParsedDocument | Exception) -> None:
    primary = _ScriptedParser(primary_result, (".pdf",))
    secondary = _ScriptedParser(_doc("from pypdf"), (".pdf",))

    doc = await FallbackParser(primary, secondary).parse(b"x", "a.pdf")

    assert doc.markdown == "from pypdf"
    assert (primary.calls, secondary.calls) == (1, 1)


async def test_fallback_prefers_primary() -> None:
    primary = _ScriptedParser(_doc("from docling"), (".pdf",))
    secondary = _ScriptedParser(_doc("from pypdf"), (".pdf",))
    fallback = FallbackParser(primary, secondary)

    assert (await fallback.parse(b"x", "a.pdf")).markdown == "from docling"
    assert secondary.calls == 0
    assert fallback.supports("a.pdf")
    assert not fallback.supports("a.csv")


def _registry() -> ParserRegistry:
    return ParserRegistry(
        [PypdfParser(), DocxParser(), HtmlParser(), MarkdownParser(), TextParser(), CsvParser()]
    )


async def test_registry_dispatches_by_content_type_without_extension() -> None:
    doc = await _registry().parse(
        b"<h1>Help</h1><p>Call us.</p>", "https://shop.test/help", "text/html; charset=utf-8"
    )
    assert doc.metadata["parser"] == "html"
    assert doc.title == "Help"


async def test_fallback_passes_content_type_through() -> None:
    primary = _ScriptedParser(RuntimeError("down"), (".pdf",))
    secondary = HtmlParser()
    doc = await FallbackParser(primary, secondary).parse(b"<p>ok</p>", "page", "text/html")
    assert doc.markdown == "ok"
    assert primary.calls == 0  # primary does not support text/html, so it is skipped


@pytest.mark.parametrize(
    ("filename", "content_type", "data", "parser"),
    [
        ("prices.csv", "text/plain", b"name,price\nRice,85\n", "csv"),  # common browser label
        ("prices.csv", "application/vnd.ms-excel", b"name,price\nRice,85\n", "csv"),
        ("faq.md", "application/pdf", b"# FAQ\n\nAnswer.", "markdown"),  # wrong label
        ("faq.md", "application/octet-stream", b"# FAQ\n\nAnswer.", "markdown"),
        ("page.php", "text/html", b"<h1>Help</h1><p>Call us.</p>", "html"),  # unknown suffix
    ],
)
async def test_registry_prefers_a_known_extension_over_the_content_type(
    filename: str, content_type: str, data: bytes, parser: str
) -> None:
    doc = await _registry().parse(data, filename, content_type)
    assert doc.metadata["parser"] == parser


async def test_registry_dispatches_by_extension_case_insensitive() -> None:
    doc = await _registry().parse(b"# FAQ\n\nAnswer.", "FAQ.MD")
    assert doc.metadata["parser"] == "markdown"


def test_registry_supports_by_extension_or_content_type() -> None:
    registry = _registry()
    assert registry.supports("page", "text/html; charset=utf-8")
    assert registry.supports("report.pdf")
    assert not registry.supports("image.png", "image/png")


@pytest.mark.parametrize(
    ("data", "filename", "message"),
    [
        (b"data", "photo.png", "Unsupported file type: .png"),
        (b"data", "https://x.test/img", "Unsupported file type: https://x.test/img"),
        (b"data", "README", "Unsupported file type: README"),
        (b"", "empty.txt", "empty.txt is empty"),
        (b"  \n\n ", "blank.txt", "No text could be extracted"),
    ],
)
async def test_registry_rejects_bad_input(data: bytes, filename: str, message: str) -> None:
    with pytest.raises(ValidationFailed, match=message):
        await _registry().parse(data, filename)
