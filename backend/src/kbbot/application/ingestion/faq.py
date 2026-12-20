"""Turn question/answer rows into one FAQ document per intent, and ingest them.

Built for datasets like Bitext customer support, where each row is one customer message
(``instruction``) with its intent, category and an agent reply (``response``). Many rows say
the same thing in different words, so rows are grouped by intent: the FAQ document lists a
few of the question variants and one answer.

The variants and the answer sit in **one section** (no headings in between) because chunks
never cross a heading: retrieval then finds the answer through any of the phrasings.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

import structlog

from kbbot.application.ingestion.ingest_document import IngestDocument, IngestRequest, IngestStatus
from kbbot.domain.models import Source, SourceStatus, SourceType, utcnow
from kbbot.domain.ports import DocumentRepository

log = structlog.get_logger(__name__)

_PLACEHOLDER = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_SPACES = re.compile(r"[ \t]+")
_HEADING = re.compile(r"^\s{0,3}#+\s*")
_WORD = re.compile(r"\w+")


@dataclass(frozen=True, slots=True, kw_only=True)
class FaqDocument:
    """One intent: how customers ask it and the answer to give."""

    intent: str
    category: str | None
    title: str
    questions: tuple[str, ...]
    answer: str
    rows: int

    @property
    def filename(self) -> str:
        return f"{self.intent}.md"

    @property
    def markdown(self) -> str:
        questions = "\n".join(f"- {q}" for q in self.questions)
        return (
            f"# {self.title}\n\n"
            f"Customers ask this in different ways, for example:\n\n{questions}\n\n"
            f"Answer:\n\n{self.answer}\n"
        )


def humanize(intent: str) -> str:
    """``cancel_order`` → ``Cancel order``."""
    words = intent.replace("-", "_").split("_")
    text = " ".join(w for w in words if w)
    return text[:1].upper() + text[1:].lower() if text else intent


def clean_text(text: str) -> str:
    """Tidy whitespace, show ``{{Order Number}}`` placeholders as ``[Order Number]``.

    Leading ``#`` marks are removed so an answer can never start a new section (which would
    separate it from its questions).
    """
    text = _PLACEHOLDER.sub(lambda m: f"[{m.group(1)}]", text.replace("\r\n", "\n"))
    lines = [_SPACES.sub(" ", _HEADING.sub("", line)).strip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _key(question: str) -> str:
    return " ".join(question.casefold().split()).rstrip("?.! ")


def build_faq_documents(
    rows: Iterable[Mapping[str, Any]],
    *,
    max_questions: int = 8,
    intent_key: str = "intent",
    category_key: str = "category",
    question_key: str = "instruction",
    answer_key: str = "response",
) -> list[FaqDocument]:
    """Group rows by intent; rows missing an intent, question or answer are skipped.

    Questions: duplicates (ignoring case, spacing and end punctuation) are merged; the most
    frequent come first, then the shortest. Answer: the most frequent; ties go to the most
    typical one (see :func:`_typical`), then the shortest. The output is sorted by intent and
    the same for the same rows, in any order.
    """
    if max_questions <= 0:
        raise ValueError("max_questions must be > 0")
    questions: dict[str, Counter[str]] = defaultdict(Counter)
    spellings: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    answers: dict[str, Counter[str]] = defaultdict(Counter)
    categories: dict[str, Counter[str]] = defaultdict(Counter)
    counts: Counter[str] = Counter()

    for row in rows:
        intent = str(row.get(intent_key) or "").strip()
        question = clean_text(str(row.get(question_key) or ""))
        answer = clean_text(str(row.get(answer_key) or ""))
        if not intent or not question or not answer:
            continue
        key = _key(question)
        spellings[(intent, key)][question] += 1
        questions[intent][key] += 1
        answers[intent][answer] += 1
        category = str(row.get(category_key) or "").strip()
        if category:
            categories[intent][category] += 1
        counts[intent] += 1

    documents = []
    for intent in sorted(counts):
        shown = {key: _pick(spellings[(intent, key)]) for key in questions[intent]}
        ranked = sorted(
            questions[intent].items(), key=lambda item: (-item[1], len(shown[item[0]]), item[0])
        )
        documents.append(
            FaqDocument(
                intent=intent,
                category=_pick(categories[intent]) if categories[intent] else None,
                title=humanize(intent),
                questions=tuple(shown[key] for key, _ in ranked[:max_questions]),
                answer=_typical(answers[intent]),
                rows=counts[intent],
            )
        )
    return documents


def _pick(counter: Counter[str]) -> str:
    """Most frequent; ties go to the shortest, then alphabetical (independent of row order)."""
    return min(counter.items(), key=lambda item: (-item[1], len(item[0]), item[0]))[0]


def _typical(answers: Counter[str]) -> str:
    """Most frequent answer; ties go to the most typical, then the shortest, then alphabetical.

    In generated datasets every reply is worded differently, so frequency alone ties them all
    and "shortest" would pick the least helpful outlier. Typical = closest to the centroid of
    the intent's replies: the words it shares with the others (weighted by how many replies use
    them), divided by sqrt(its own word count) so long replies don't win by size alone.
    """
    words = {answer: frozenset(_WORD.findall(answer.casefold())) for answer in answers}
    usage: Counter[str] = Counter()
    for answer, count in answers.items():
        for word in words[answer]:
            usage[word] += count

    def typicality(answer: str) -> float:
        own = words[answer]
        # Integer sum first: the result must not depend on set iteration order.
        return sum(usage[w] for w in own) / math.sqrt(len(own)) if own else 0.0

    return min(
        answers.items(),
        key=lambda item: (-item[1], -typicality(item[0]), len(item[0]), item[0]),
    )[0]


@dataclass(slots=True)
class ImportSummary:
    """What an import did."""

    ingested: int = 0
    skipped: int = 0
    chunks: int = 0
    documents: list[str] = field(default_factory=list)


class ImportFaqDocuments:
    """Ingest FAQ documents for a tenant under one dataset source (idempotent by content hash)."""

    def __init__(
        self, *, documents: DocumentRepository, ingest: Callable[[], IngestDocument]
    ) -> None:
        self._documents = documents
        self._ingest = ingest

    async def execute(
        self,
        tenant_id: str,
        *,
        dataset: str,
        faqs: Iterable[FaqDocument],
        force: bool = False,
        on_progress: Callable[[FaqDocument, IngestStatus], None] | None = None,
    ) -> ImportSummary:
        source = await self._source(tenant_id, dataset)
        summary = ImportSummary()
        try:
            for faq in faqs:
                result = await self._ingest().execute(
                    IngestRequest(
                        tenant_id=tenant_id,
                        source_id=source.id,
                        uri=f"hf://{dataset}/{faq.intent}",
                        filename=faq.filename,
                        data=faq.markdown.encode(),
                        content_type="text/markdown",
                        title=faq.title,
                        metadata={
                            "dataset": dataset,
                            "intent": faq.intent,
                            "category": faq.category,
                            "rows": faq.rows,
                        },
                        force=force,
                    )
                )
                if result.status is IngestStatus.INGESTED:
                    summary.ingested += 1
                    summary.chunks += result.chunks
                else:
                    summary.skipped += 1
                summary.documents.append(result.document.id)
                if on_progress is not None:
                    on_progress(faq, result.status)
        except BaseException:
            await self._set_status(source, SourceStatus.FAILED)
            raise
        await self._set_status(source, SourceStatus.READY)
        log.info(
            "faq.imported", dataset=dataset, ingested=summary.ingested, skipped=summary.skipped
        )
        return summary

    async def _source(self, tenant_id: str, dataset: str) -> Source:
        uri = f"hf://{dataset}"
        existing = next(
            (
                s
                for s in await self._documents.list_sources(tenant_id)
                if s.type is SourceType.HF_DATASET and s.uri == uri
            ),
            None,
        )
        source = existing or Source(
            tenant_id=tenant_id, type=SourceType.HF_DATASET, name=dataset, uri=uri
        )
        source = replace(source, status=SourceStatus.SYNCING, updated_at=utcnow())
        await self._documents.save_source(source)
        return source

    async def _set_status(self, source: Source, status: SourceStatus) -> None:
        await self._documents.save_source(replace(source, status=status, updated_at=utcnow()))
