"""Structure-aware chunker: headings, then paragraphs, then sentences (English and Bangla).

A document's Markdown is split into sections by heading. Within a section, blocks are cut
into pieces (sentences for prose, rows for tables and lists, whole code blocks), and pieces
are packed into chunks of at most ``chunk_size`` tokens. Consecutive chunks of a section
share up to ``chunk_overlap`` tokens of whole trailing pieces. Every chunk starts with
``"Title > Heading > Subheading"`` so it can be understood (and embedded) on its own.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from kbbot.application.ingestion.tokens import ApproxTokenCounter, TokenCounter
from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import ParsedDocument, TextChunk, freeze

_HEADING = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<text>.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
# Numbered items have at most 3 digits, so a paragraph starting "2023. That year" is prose.
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d{1,3}[.)])\s+")
_CONTINUATION = re.compile(r"^\s+\S")
# "1." at the very start of a sentence numbers it ("1. Introduction"); it does not end one.
_NUMBER_MARKER = re.compile(r"\d{1,3}")
_TABLE_ROW = re.compile(r"^\s*\|")
# Latin sentence ends need whitespace after them (so "3.5" and "example.com" stay whole);
# the Bangla danda "।" (and double danda "॥") ends a sentence even without a space.
_SENTENCE_END = re.compile(
    r"(?P<latin>[.!?]+[\"'\u201d\u2019)\]]*)\s+|(?P<danda>[\u0964\u0965]+[\"'\u201d\u2019)\]]*)\s*"
)
# A single "." after these words is an abbreviation, not a sentence end.
_ABBREVIATIONS = frozenset(
    {"e.g", "i.e", "etc", "vs", "mr", "mrs", "ms", "dr", "st", "no", "approx", "tk", "inc", "ltd"}
    | {"a.m", "p.m", "jan", "feb", "aug", "sep", "sept", "oct", "nov", "dec"}
)
_PATH_SEPARATOR = " > "

PARAGRAPH = "\n\n"
LINE = "\n"
SPACE = " "
GLUE = ""


@dataclass(frozen=True, slots=True)
class _Piece:
    """An unbreakable unit; ``joiner`` goes before it when it follows another piece."""

    text: str
    joiner: str
    tokens: int


@dataclass(frozen=True, slots=True)
class _Section:
    path: tuple[str, ...]
    blocks: tuple[str, ...]


def split_sentences(text: str) -> list[str]:
    """Split prose into sentences; line breaks inside a paragraph count as spaces."""
    text = " ".join(text.split())
    sentences: list[str] = []
    start = 0
    for match in _SENTENCE_END.finditer(text):
        group = "latin" if match["latin"] else "danda"
        end = match.end(group)
        if group == "latin" and _is_abbreviation(
            text[start : match.start()], match[group], text[match.end() : match.end() + 1]
        ):
            continue
        if sentence := text[start:end].strip():
            sentences.append(sentence)
        start = match.end()
    if tail := text[start:].strip():
        sentences.append(tail)
    return sentences


def _is_abbreviation(before: str, terminator: str, next_char: str) -> bool:
    """A lone "." after a known abbreviation, or followed by a lower-case word ("5 p.m. ship")."""
    if terminator != ".":
        return False
    if next_char.islower() or _NUMBER_MARKER.fullmatch(before.strip()):
        return True
    last_word = before.rsplit(maxsplit=1)[-1] if before.strip() else ""
    return last_word.lower().rstrip(".") in _ABBREVIATIONS


def split_sections(markdown: str) -> list[_Section]:
    """Group blocks under their heading path; headings inside code fences are ignored."""
    sections: list[_Section] = []
    stack: list[tuple[int, str]] = []
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False

    def close_block() -> None:
        if current:
            blocks.append("\n".join(current).strip("\n"))
            current.clear()

    def close_section() -> None:
        close_block()
        if any(b.strip() for b in blocks):
            sections.append(_Section(tuple(text for _, text in stack), tuple(blocks)))
        blocks.clear()

    for line in markdown.splitlines():
        if _FENCE.match(line):
            if not in_fence:
                close_block()
            current.append(line)
            in_fence = not in_fence
            if not in_fence:
                close_block()
            continue
        if in_fence:
            current.append(line)
            continue
        heading = _HEADING.match(line)
        if heading:
            close_section()
            level = len(heading["hashes"])
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, heading["text"]))
        elif not line.strip():
            close_block()
        else:
            current.append(line)
    close_section()
    return sections


def passage_body(chunk_text: str) -> str:
    """A chunk's text without the title and headings that the chunker puts in front of it."""
    _, _, body = chunk_text.partition(PARAGRAPH)
    return body or chunk_text


class StructureAwareChunker:
    """ChunkerPort that respects document structure and both English and Bangla sentences."""

    def __init__(
        self,
        *,
        chunk_size: int,
        chunk_overlap: int,
        counter: TokenCounter | None = None,
    ) -> None:
        if chunk_size <= 0 or not 0 <= chunk_overlap < chunk_size:
            raise ValidationFailed("chunk_size must be > 0 and 0 <= chunk_overlap < chunk_size")
        self._size = chunk_size
        self._overlap = chunk_overlap
        self._counter = counter or ApproxTokenCounter()

    def chunk(self, document: ParsedDocument) -> list[TextChunk]:
        """Chunks in reading order, positions numbered from 0."""
        chunks: list[TextChunk] = []
        for section in split_sections(document.markdown):
            path = self._display_path(document.title, section.path)
            prefix, budget = self._prefix_and_budget(document.title, path)
            for body in self._pack(self._pieces(section, budget), budget):
                text = f"{prefix}{PARAGRAPH}{body}"
                chunks.append(
                    TextChunk(
                        text=text,
                        position=len(chunks),
                        metadata=freeze(
                            {"heading_path": path, "tokens": self._counter.count(text)}
                        ),
                    )
                )
        return chunks

    # ------------------------------------------------------------------ prefix

    @staticmethod
    def _display_path(title: str, path: tuple[str, ...]) -> tuple[str, ...]:
        """Headings below the title; a first heading that repeats the title is dropped."""
        if path and path[0].strip().casefold() == title.strip().casefold():
            return path[1:]
        return path

    def _prefix_and_budget(self, title: str, path: tuple[str, ...]) -> tuple[str, int]:
        prefix = _PATH_SEPARATOR.join(p for p in (title, *path) if p.strip())
        budget = self._size - self._counter.count(prefix)
        if budget < self._size // 2 and path:  # very deep or long headings: keep the nearest
            prefix = _PATH_SEPARATOR.join(p for p in (title, path[-1]) if p.strip())
            budget = self._size - self._counter.count(prefix)
        return prefix, max(budget, self._size // 2)

    # ------------------------------------------------------------------ pieces

    def _pieces(self, section: _Section, budget: int) -> Iterator[_Piece]:
        for block in section.blocks:
            lines = block.splitlines()
            if _FENCE.match(lines[0]):
                parts, joiner = [block], LINE
            elif _is_table(lines) or _is_list(lines):
                parts, joiner = lines, LINE  # tables and lists break between rows/items
            else:
                parts, joiner = split_sentences(block), SPACE
            for index, part in enumerate(parts):
                first_joiner = PARAGRAPH if index == 0 else joiner
                yield from self._fit(part, first_joiner, budget)

    def _fit(self, text: str, joiner: str, budget: int) -> Iterator[_Piece]:
        """The text as one piece, or hard-split into word groups when it exceeds ``budget``."""
        tokens = self._counter.count(text)
        if tokens <= budget:
            yield _Piece(text, joiner, tokens)
            return
        # Words are counted once each and summed (linear time); spaces cost no tokens.
        words: list[str] = []
        used = 0
        for word in text.split(" "):
            word_tokens = self._counter.count(word)
            if word_tokens > budget:
                if words:
                    yield self._piece(" ".join(words), joiner)
                    joiner, words, used = SPACE, [], 0
                yield from self._split_long_word(word, joiner, budget)
                joiner = SPACE
                continue
            if words and used + word_tokens > budget:
                yield self._piece(" ".join(words), joiner)
                joiner, words, used = SPACE, [], 0
            words.append(word)
            used += word_tokens
        if words:
            yield self._piece(" ".join(words), joiner)

    def _split_long_word(self, word: str, joiner: str, budget: int) -> Iterator[_Piece]:
        """A single "word" over budget (a long URL, a code line) is cut by characters.

        The parts are glued back with an empty joiner, so the word is never broken by spaces.
        """
        step = max(budget, 1)
        while self._counter.count(word[:step]) > budget and step > 1:
            step //= 2
        for start in range(0, len(word), step):
            yield self._piece(word[start : start + step], joiner if start == 0 else GLUE)

    def _piece(self, text: str, joiner: str) -> _Piece:
        return _Piece(text, joiner, self._counter.count(text))

    # ------------------------------------------------------------------ packing

    def _pack(self, pieces: Iterator[_Piece], budget: int) -> Iterator[str]:
        overlap_budget = min(self._overlap, budget // 2)
        current: list[_Piece] = []
        used = 0
        for piece in pieces:
            if current and used + piece.tokens > budget:
                yield _join(current)
                current = _tail(current, overlap_budget)
                used = sum(p.tokens for p in current)
                while current and used + piece.tokens > budget:
                    used -= current.pop(0).tokens
            current.append(piece)
            used += piece.tokens
        if current:
            yield _join(current)


def _is_table(lines: list[str]) -> bool:
    return all(_TABLE_ROW.match(line) for line in lines)


def _is_list(lines: list[str]) -> bool:
    """Every line is an item or an indented continuation.

    A hard-wrapped PDF paragraph that merely starts with "1. Introduction" is prose: its
    other lines are neither items nor indented.
    """
    return bool(_LIST_ITEM.match(lines[0])) and all(
        _LIST_ITEM.match(line) or _CONTINUATION.match(line) for line in lines[1:]
    )


def _tail(pieces: list[_Piece], budget: int) -> list[_Piece]:
    """Trailing pieces worth at most ``budget`` tokens, never the whole chunk."""
    tail: list[_Piece] = []
    used = 0
    for piece in reversed(pieces[1:]):
        if used + piece.tokens > budget:
            break
        tail.insert(0, piece)
        used += piece.tokens
    return tail


def _join(pieces: list[_Piece]) -> str:
    return pieces[0].text + "".join(p.joiner + p.text for p in pieces[1:])
