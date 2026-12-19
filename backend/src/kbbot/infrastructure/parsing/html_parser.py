"""HTML pages: strip page chrome, keep the main content, convert to Markdown."""

from __future__ import annotations

from bs4 import BeautifulSoup, Tag
from markdownify import ATX, markdownify

from kbbot.domain.models import ParsedDocument
from kbbot.infrastructure.parsing.base import SyncParser, make_document

# Never content: scripts, styling, navigation and form controls. <form> itself stays:
# ASP.NET WebForms pages wrap the whole page in one.
_ALWAYS_DROP = (
    "script",
    "style",
    "noscript",
    "template",
    "nav",
    "aside",
    "iframe",
    "svg",
    "input",
    "select",
    "textarea",
    "button",
)
# Site-wide header/footer bars; kept when they belong to the main content or an article.
_CHROME = ("header", "footer")


class HtmlParser(SyncParser):
    """``.html`` / ``.htm`` and ``text/html`` responses."""

    name = "html"
    mime = "text/html"
    extensions = frozenset({".html", ".htm"})
    content_types = frozenset({"text/html", "application/xhtml+xml"})

    def _parse(self, data: bytes, filename: str) -> ParsedDocument:
        # Bytes, not str: BeautifulSoup honours the BOM and <meta charset> (e.g. windows-1252).
        soup = BeautifulSoup(data, "html.parser")
        title = soup.title.get_text(strip=True) if soup.title else None
        for tag in soup.find_all(_ALWAYS_DROP):
            tag.decompose()
        for tag in soup.find_all(_CHROME):
            if tag.find_parent(("main", "article")) is None:
                tag.decompose()
        root = soup.find("main") or soup.find("article") or soup.body or soup
        html = str(root) if isinstance(root, Tag) else str(soup)
        markdown = markdownify(html, heading_style=ATX, bullets="-", strip=["a", "img"])
        return make_document(
            title=title, markdown=markdown, filename=filename, mime=self.mime, parser=self.name
        )
