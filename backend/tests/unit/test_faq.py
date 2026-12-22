import importlib.util
import os
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from kbbot.application.ingestion.chunker import StructureAwareChunker
from kbbot.application.ingestion.faq import (
    FaqDocument,
    ImportFaqDocuments,
    build_faq_documents,
    clean_text,
    humanize,
)
from kbbot.application.ingestion.ingest_document import IngestDocument, IngestStatus
from kbbot.core.errors import ServiceUnavailable
from kbbot.domain.models import ParsedDocument, SourceStatus, SourceType
from kbbot.infrastructure.parsing.markdown_parser import MarkdownParser
from kbbot.infrastructure.parsing.registry import ParserRegistry
from tests.fakes import FakeEmbedder, InMemoryDocumentRepository, InMemoryVectorStore

BACKEND = Path(__file__).resolve().parents[2]
DATASET = "bitext/Bitext-customer-support-llm-chatbot-training-dataset"


def row(intent: str, question: str, answer: str, category: str = "ORDER") -> dict[str, str]:
    return {"intent": intent, "instruction": question, "response": answer, "category": category}


ROWS = [
    row("cancel_order", "how do I cancel my order?", "Go to Orders and press Cancel."),
    row("cancel_order", "How do I cancel my order", "Go to Orders and press Cancel."),
    row("cancel_order", "HOW  DO I CANCEL MY ORDER!", "A longer answer that explains cancelling."),
    row("cancel_order", "cancel order {{Order Number}}", "Cancel it under Orders."),
    row("cancel_order", "i want to cancel a purchase", "Go to Orders and press Cancel."),
    row("track_refund", "where is my refund", "Refunds take 3 days.", "REFUND"),
    row("track_refund", "", "missing question is skipped", "REFUND"),
    row("", "no intent", "skipped"),
]


def test_rows_are_grouped_into_one_faq_per_intent() -> None:
    cancel, refund = build_faq_documents(ROWS)

    assert cancel.intent == "cancel_order"
    assert cancel.title == "Cancel order"
    assert cancel.category == "ORDER"
    assert cancel.rows == 5
    # Duplicates ignoring case, spacing and end punctuation merge; most frequent first.
    assert cancel.questions[0] == "How do I cancel my order"  # shortest spelling of the top one
    assert len(cancel.questions) == 3
    assert "cancel order [Order Number]" in cancel.questions
    assert cancel.answer == "Go to Orders and press Cancel."  # most frequent answer

    assert refund.rows == 1  # the row without a question is skipped
    assert refund.category == "REFUND"


def test_answer_ties_go_to_the_shortest_and_questions_are_capped() -> None:
    answers = ["bbbb", "aa", "ccc"]
    rows = [row("x", f"question number {i}", answer) for i, answer in enumerate(answers)]
    (faq,) = build_faq_documents(rows, max_questions=2)
    assert faq.answer == "aa"
    assert len(faq.questions) == 2
    with pytest.raises(ValueError, match="max_questions"):
        build_faq_documents(rows, max_questions=0)


def test_unique_answers_pick_the_typical_reply_not_the_shortest_outlier() -> None:
    # Generated datasets word every reply differently, so frequency ties them all.
    answers = [
        "To cancel order [Order Number], open Orders, pick the order and press Cancel.",
        "You can cancel order [Order Number]: open Orders, choose the order and press Cancel.",
        "Open Orders, select order [Order Number] and press Cancel to cancel it.",
        "Sure, done.",
        "Thanks for reaching out! We value every customer and are always happy to help with "
        "anything at all, any time of day, whatever you might need from our friendly team.",
    ]
    rows = [row("cancel_order", f"question {i}", answer) for i, answer in enumerate(answers)]
    (faq,) = build_faq_documents(rows)
    assert faq.answer in answers[:3]
    assert build_faq_documents(list(reversed(rows))) == [faq]


def test_output_is_deterministic_for_the_same_rows() -> None:
    assert build_faq_documents(ROWS) == build_faq_documents(list(reversed(ROWS)))


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Call {{Customer Support Phone Number}} now", "Call [Customer Support Phone Number] now"),
        ("too    many   spaces\r\nnext line", "too many spaces\nnext line"),
        ("## Steps\n1. Open Orders", "Steps\n1. Open Orders"),  # never a new section
        ("a\n\n\n\nb", "a\n\nb"),
    ],
)
def test_clean_text(raw: str, clean: str) -> None:
    assert clean_text(raw) == clean


@pytest.mark.parametrize(
    ("intent", "title"),
    [("cancel_order", "Cancel order"), ("check-invoice", "Check invoice"), ("FAQ", "Faq")],
)
def test_humanize(intent: str, title: str) -> None:
    assert humanize(intent) == title


def test_questions_and_answer_stay_together_in_one_chunk() -> None:
    answer = (
        "I'm sorry to hear you want to cancel order [Order Number]. Here is how:\n\n"
        "1. Sign in to your account.\n2. Open Orders and pick the order.\n"
        "3. Press Cancel and confirm.\n\n"
        "If you need help, call [Customer Support Phone Number] during [Customer Support Hours]."
    )
    faq = FaqDocument(
        intent="cancel_order",
        category="ORDER",
        title="Cancel order",
        questions=tuple(f"can you help me cancel order number {i} please" for i in range(8)),
        answer=answer,
        rows=1000,
    )
    chunker = StructureAwareChunker(chunk_size=512, chunk_overlap=64)
    chunks = chunker.chunk(ParsedDocument(title=faq.title, markdown=faq.markdown))
    assert len(chunks) == 1
    assert "cancel order number 0" in chunks[0].text
    assert "Press Cancel and confirm" in chunks[0].text
    assert chunks[0].text.startswith("Cancel order")


def make_import() -> tuple[ImportFaqDocuments, InMemoryDocumentRepository, InMemoryVectorStore]:
    documents, vectors = InMemoryDocumentRepository(), InMemoryVectorStore()
    use_case = ImportFaqDocuments(
        documents=documents,
        ingest=lambda: IngestDocument(
            parser=ParserRegistry([MarkdownParser()]),
            chunker=StructureAwareChunker(chunk_size=512, chunk_overlap=64),
            embedder=FakeEmbedder(),
            vectors=vectors,
            documents=documents,
        ),
    )
    return use_case, documents, vectors


async def test_import_is_idempotent_and_reuses_the_dataset_source() -> None:
    use_case, documents, vectors = make_import()
    faqs = build_faq_documents(ROWS)
    seen: list[tuple[str, IngestStatus]] = []

    first = await use_case.execute(
        "demo", dataset=DATASET, faqs=faqs, on_progress=lambda f, s: seen.append((f.intent, s))
    )
    assert (first.ingested, first.skipped) == (2, 0)
    assert first.chunks == len(vectors.records)
    assert seen == [
        ("cancel_order", IngestStatus.INGESTED),
        ("track_refund", IngestStatus.INGESTED),
    ]

    second = await use_case.execute("demo", dataset=DATASET, faqs=faqs)
    assert (second.ingested, second.skipped) == (0, 2)
    assert second.documents == first.documents

    (source,) = documents.sources.values()
    assert source.type is SourceType.HF_DATASET
    assert source.uri == f"hf://{DATASET}"
    assert source.status is SourceStatus.READY
    uris = sorted(d.uri for d in documents.documents.values())
    assert uris == [f"hf://{DATASET}/cancel_order", f"hf://{DATASET}/track_refund"]
    cancel = next(d for d in documents.documents.values() if d.uri.endswith("cancel_order"))
    assert cancel.title == "Cancel order"
    assert cancel.metadata["intent"] == "cancel_order"
    assert cancel.metadata["category"] == "ORDER"


async def test_failed_import_marks_the_source_failed() -> None:
    class BrokenEmbedder(FakeEmbedder):
        async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            raise ServiceUnavailable("The local models are not installed")

    documents = InMemoryDocumentRepository()
    use_case = ImportFaqDocuments(
        documents=documents,
        ingest=lambda: IngestDocument(
            parser=ParserRegistry([MarkdownParser()]),
            chunker=StructureAwareChunker(chunk_size=512, chunk_overlap=64),
            embedder=BrokenEmbedder(),
            vectors=InMemoryVectorStore(),
            documents=documents,
        ),
    )
    with pytest.raises(ServiceUnavailable):
        await use_case.execute("demo", dataset=DATASET, faqs=build_faq_documents(ROWS))
    (source,) = documents.sources.values()
    assert source.status is SourceStatus.FAILED


def load_script() -> ModuleType:
    path = BACKEND / "scripts" / "load_hf_datasets.py"
    spec = importlib.util.spec_from_file_location("load_hf_datasets", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_script_arguments() -> None:
    script = load_script()
    args = script.parse_args(["--limit", "2000", "--tenant", "acme", "--force"])
    assert (args.limit, args.tenant, args.force, args.questions) == (2000, "acme", True, 8)
    assert script.parse_args([]).dataset == DATASET
    for bad in (["--tenant", "Bad Tenant"], ["--limit", "0"], ["--questions", "-1"]):
        with pytest.raises(SystemExit):
            script.parse_args(bad)


def test_script_downloads_into_the_settings_hf_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`datasets` reads HF_HOME at import time, so it must be set before the download."""
    script = load_script()
    monkeypatch.setenv("HF_HOME", "placeholder")  # so teardown restores the original state
    monkeypatch.delenv("HF_HOME")
    monkeypatch.setattr(script, "get_settings", lambda: SimpleNamespace(hf_home=tmp_path))
    monkeypatch.setattr(script, "configure_logging", lambda *a, **k: None)
    seen: dict[str, str | None] = {}

    def read_split(name: str, split: str) -> Iterator[dict[str, str]]:
        seen["HF_HOME"] = os.environ.get("HF_HOME")
        yield from ()

    monkeypatch.setattr(script, "read_split", read_split)

    assert script.main([]) == 1  # no rows -> nothing to ingest
    assert seen == {"HF_HOME": str(tmp_path)}


def test_script_samples_rows_across_intents(monkeypatch: pytest.MonkeyPatch) -> None:
    """The dataset stores its rows grouped by intent, so the first ones would be one intent."""
    script = load_script()
    rows = [row(intent, f"q{i}", "a") for intent in ("a", "b", "c") for i in range(20)]
    monkeypatch.setattr(script, "read_split", lambda name, split: iter(rows))

    sample = script.load_rows(DATASET, limit=12, seed=42)

    assert len(sample) == 12
    assert len({r["intent"] for r in sample}) > 1  # the first 12 rows are all intent "a"
    assert script.load_rows(DATASET, limit=12, seed=42) == sample  # the seed repeats it
    assert script.load_rows(DATASET, limit=None, seed=42) == rows
    assert script.load_rows(DATASET, limit=999, seed=42) == rows
