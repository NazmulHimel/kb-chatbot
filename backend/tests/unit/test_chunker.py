import re
from itertools import pairwise

import pytest

from kbbot.application.ingestion.chunker import (
    StructureAwareChunker,
    split_sections,
    split_sentences,
)
from kbbot.application.ingestion.tokens import ApproxTokenCounter
from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import ParsedDocument, TextChunk


class WordCounter:
    """One token per whitespace-separated word: easy to reason about in tests."""

    def count(self, text: str) -> int:
        return len(text.split())


def chunker(size: int = 50, overlap: int = 0) -> StructureAwareChunker:
    return StructureAwareChunker(chunk_size=size, chunk_overlap=overlap, counter=WordCounter())


def doc(markdown: str, title: str = "Guide") -> ParsedDocument:
    return ParsedDocument(title=title, markdown=markdown)


def body(chunk: TextChunk) -> str:
    """Chunk text without the "Title > Heading" prefix line."""
    return chunk.text.split("\n\n", 1)[1]


# --------------------------------------------------------------------------- sentences


def test_english_sentences_respect_abbreviations_and_decimals() -> None:
    text = "Delivery takes approx. 3.5 days, e.g. in Dhaka. Visit shop.example.com now! Done?"
    assert split_sentences(text) == [
        "Delivery takes approx. 3.5 days, e.g. in Dhaka.",
        "Visit shop.example.com now!",
        "Done?",
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Order before 5 p.m. ship today.", ["Order before 5 p.m. ship today."]),
        ("Open 9 a.m. Closed Fri.", ["Open 9 a.m. Closed Fri."]),
        ("Pay Tk. 60 now. Thanks.", ["Pay Tk. 60 now.", "Thanks."]),
        ("It ships. Then it arrives.", ["It ships.", "Then it arrives."]),
    ],
)
def test_lowercase_continuation_and_abbreviations(text: str, expected: list[str]) -> None:
    assert split_sentences(text) == expected


def test_bangla_danda_ends_sentences_with_or_without_space() -> None:
    text = "অর্ডার ২ দিনে পৌঁছাবে। ফেরত ৭ দিনের মধ্যে।টাকা ফেরত বিকাশে হবে॥ ধন্যবাদ"
    assert split_sentences(text) == [
        "অর্ডার ২ দিনে পৌঁছাবে।",
        "ফেরত ৭ দিনের মধ্যে।",
        "টাকা ফেরত বিকাশে হবে॥",
        "ধন্যবাদ",
    ]


def test_mixed_language_and_hard_wrapped_lines() -> None:
    text = "Refunds go to bKash.\nবিকাশে টাকা যাবে।\nThanks"
    assert split_sentences(text) == ["Refunds go to bKash.", "বিকাশে টাকা যাবে।", "Thanks"]


def test_closing_quotes_stay_with_their_sentence() -> None:
    assert split_sentences('He said "Ship it." Then left.') == ['He said "Ship it."', "Then left."]


# --------------------------------------------------------------------------- sections


def test_sections_follow_heading_levels() -> None:
    markdown = "intro\n\n# A\n\na1\n\n## A.1\n\nx\n\n### A.1.a\n\ny\n\n## A.2\n\nz\n\n# B\n\nb"
    paths = [s.path for s in split_sections(markdown)]
    assert paths == [(), ("A",), ("A", "A.1"), ("A", "A.1", "A.1.a"), ("A", "A.2"), ("B",)]


def test_headings_inside_code_fences_are_not_sections() -> None:
    markdown = "# Setup\n\n```bash\n# install\npip install x\n```\n\nafter"
    sections = split_sections(markdown)
    assert [s.path for s in sections] == [("Setup",)]
    assert sections[0].blocks == ("```bash\n# install\npip install x\n```", "after")


def test_heading_without_body_makes_no_section() -> None:
    assert [s.path for s in split_sections("# Policy\n## Returns\n\nText.")] == [
        ("Policy", "Returns")
    ]


# --------------------------------------------------------------------------- chunking


def test_each_section_gets_its_heading_path_prefix() -> None:
    markdown = "# Returns\n\nReturn in 7 days.\n\n## Refunds\n\nRefund in 3 days."
    chunks = chunker().chunk(doc(markdown, title="Help Center"))

    assert [c.text for c in chunks] == [
        "Help Center > Returns\n\nReturn in 7 days.",
        "Help Center > Returns > Refunds\n\nRefund in 3 days.",
    ]
    assert [c.position for c in chunks] == [0, 1]
    assert chunks[1].metadata["heading_path"] == ("Returns", "Refunds")


def test_first_heading_equal_to_title_is_not_repeated() -> None:
    chunks = chunker().chunk(doc("# Shipping\n\nTwo days.", title="Shipping"))
    assert chunks[0].text == "Shipping\n\nTwo days."
    assert chunks[0].metadata["heading_path"] == ()


def test_small_paragraphs_share_a_chunk() -> None:
    chunks = chunker().chunk(doc("One.\n\nTwo.\n\nThree."))
    assert [c.text for c in chunks] == ["Guide\n\nOne.\n\nTwo.\n\nThree."]


def test_long_text_splits_only_at_sentence_ends_and_fits() -> None:
    sentences = [f"Sentence {i} has exactly six words." for i in range(20)]
    chunks = chunker(size=20).chunk(doc(" ".join(sentences)))

    assert len(chunks) > 1
    for chunk in chunks:
        assert WordCounter().count(chunk.text) <= 20
        assert chunk.metadata["tokens"] == WordCounter().count(chunk.text)
        assert body(chunk).endswith(".")
        assert re.fullmatch(r"(Sentence \d+ has exactly six words\. ?)+", body(chunk))


def test_bangla_chunks_end_at_danda() -> None:
    text = " ".join(f"এটি {i} নম্বর বাক্য।" for i in range(30))
    chunks = chunker(size=15).chunk(doc(text, title="নীতি"))

    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.text.startswith("নীতি\n\n")
        assert body(chunk).endswith("।")
        assert WordCounter().count(chunk.text) <= 15


def test_overlap_repeats_whole_trailing_sentences() -> None:
    sentences = [f"Fact {i} is here." for i in range(12)]
    chunks = chunker(size=14, overlap=4).chunk(doc(" ".join(sentences)))

    assert len(chunks) > 2
    for previous, following in pairwise(chunks):
        last_sentence = split_sentences(body(previous))[-1]
        assert body(following).startswith(last_sentence)
        assert WordCounter().count(last_sentence) <= 4


def test_no_overlap_across_sections() -> None:
    chunks = chunker(size=10, overlap=5).chunk(doc("# A\n\nAlpha one.\n\n# B\n\nBeta two."))
    assert [body(c) for c in chunks] == ["Alpha one.", "Beta two."]


def test_oversized_sentence_is_hard_split_by_words() -> None:
    words = [f"w{i}" for i in range(45)]
    chunks = chunker(size=10).chunk(doc(" ".join(words), title="T"))

    assert all(WordCounter().count(c.text) <= 10 for c in chunks)
    assert " ".join(body(c) for c in chunks).split() == words  # nothing lost or reordered


def test_oversized_word_is_cut_by_characters() -> None:
    counter = ApproxTokenCounter()
    url = "https://example.com/" + "a" * 400
    chunks = StructureAwareChunker(chunk_size=40, chunk_overlap=0, counter=counter).chunk(
        doc(url, title="T")
    )
    assert len(chunks) > 1
    assert all(counter.count(c.text) <= 40 for c in chunks)
    assert "".join(body(c) for c in chunks) == url


def test_tables_and_lists_split_between_rows() -> None:
    rows = "\n".join(f"| item {i} | {i * 10} BDT |" for i in range(12))
    items = "\n".join(f"- point number {i}" for i in range(12))
    chunks = chunker(size=20).chunk(doc(f"# Prices\n\n{rows}\n\n# Notes\n\n{items}"))

    assert len(chunks) > 2
    for chunk in chunks:
        lines = body(chunk).splitlines()
        assert all(line.startswith(("|", "- ")) for line in lines)
        assert WordCounter().count(chunk.text) <= 20


def test_code_block_kept_whole_when_it_fits() -> None:
    markdown = "# API\n\n```\nGET /orders\n\nPOST /orders\n```"
    chunks = chunker().chunk(doc(markdown))
    assert body(chunks[0]) == "```\nGET /orders\n\nPOST /orders\n```"


def test_every_word_survives_chunking() -> None:
    markdown = (
        "# Payment\n\nWe accept bKash, Nagad and cards. COD is available in Dhaka.\n\n"
        "## Fees\n\n| Method | Fee |\n| --- | --- |\n| COD | 20 |\n\n"
        "## বাংলা\n\nক্যাশ অন ডেলিভারি আছে। কার্ডে ফি নেই।\n\n- one\n- two"
    )
    chunks = chunker(size=12).chunk(doc(markdown))
    chunked_words = set(" ".join(c.text for c in chunks).split())  # headings are in prefixes
    source_words = {w for w in markdown.split() if not w.startswith("#")}
    assert source_words <= chunked_words


def test_hard_wrapped_pdf_paragraph_starting_with_number_is_prose() -> None:
    pdf_text = (
        "1. Introduction\nOur store ships across Bangladesh. Orders are packed within one\n"
        "business day and handed to the courier. Delivery inside Dhaka takes two\ndays."
    )
    chunks = chunker(size=20).chunk(doc(pdf_text, title="T"))
    bodies = [body(c) for c in chunks]

    assert bodies[0].startswith("1. Introduction Our store ships across Bangladesh.")
    assert all(b.endswith(".") for b in bodies)  # no chunk ends mid-sentence
    assert "Delivery inside Dhaka takes two days." in bodies[-1]


def test_paragraph_starting_with_a_year_is_prose() -> None:
    assert split_sentences("2023. That year we opened. Then more.") == [
        "2023.",
        "That year we opened.",
        "Then more.",
    ]
    # budget = 5 - 1 (prefix "T") = 4 words. Treated as a list item, the paragraph would be
    # hard-split by words ("2023. We opened. Then" / "we grew."); as prose it splits at a
    # sentence end.
    chunks = chunker(size=5).chunk(doc("2023. We opened. Then we grew.", title="T"))
    assert [body(c) for c in chunks] == ["2023. We opened.", "Then we grew."]


def test_real_lists_with_indented_continuations_split_by_line() -> None:
    items = "1. Pack the item\n   in its box.\n2. Print the label.\n10) Drop it off."
    chunks = chunker(size=12).chunk(doc(items, title="T"))
    assert "\n".join(body(c) for c in chunks).splitlines() == items.splitlines()


def test_long_unpunctuated_text_is_chunked_in_linear_time() -> None:
    import time

    words = " ".join(f"word{i}" for i in range(60_000))
    started = time.perf_counter()
    chunks = StructureAwareChunker(chunk_size=512, chunk_overlap=64).chunk(doc(words))
    elapsed = time.perf_counter() - started

    assert len(chunks) > 100
    assert elapsed < 1.5  # was ~3 s with quadratic re-counting


def test_empty_title_leaves_no_dangling_separator() -> None:
    chunks = chunker().chunk(doc("# Fees\n\nNone.", title=""))
    assert chunks[0].text == "Fees\n\nNone."


def test_empty_document_has_no_chunks() -> None:
    assert chunker().chunk(doc("")) == []
    assert chunker().chunk(doc("# Only a heading")) == []


@pytest.mark.parametrize(("size", "overlap"), [(0, 0), (10, 10), (10, -1)])
def test_invalid_sizes_are_rejected(size: int, overlap: int) -> None:
    with pytest.raises(ValidationFailed):
        StructureAwareChunker(chunk_size=size, chunk_overlap=overlap)


# --------------------------------------------------------------------------- token estimate


def test_approx_counter_counts_words_and_punctuation() -> None:
    counter = ApproxTokenCounter()
    assert counter.count("") == 0
    assert counter.count("Hi.") == 2
    assert counter.count("internationalization") == 5  # 20 chars / 4
    assert counter.count("ফেরত।") == 3  # 4 code points / 3 -> 2, danda -> 1
    assert counter.count("a b c") < counter.count("a b c d e")
