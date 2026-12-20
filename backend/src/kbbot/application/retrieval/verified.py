"""How a verified answer is stored in the vector store, and read back by retrieval.

The **question** is the indexed text: vector search then compares the user's question with
it (so the raw cosine is a meaningful "same question?" score for the short-circuit) and BM25
matches its words. The answer travels in the metadata. The learning loop (Prompt 10) writes
records with :func:`verified_answer_record`; retrieval reads hits with
:func:`retrieved_verified_answer`.
"""

from __future__ import annotations

from collections.abc import Sequence

from kbbot.domain.models import (
    KnowledgeKind,
    RetrievedChunk,
    VectorHit,
    VectorRecord,
    VerifiedAnswer,
    freeze,
)

QUESTION = "question"
ANSWER = "answer"


def verified_answer_text(question: str, answer: str) -> str:
    """What the re-ranker and the answer prompt see."""
    return f"Question: {question}\nAnswer: {answer}"


def verified_answer_record(answer: VerifiedAnswer, embedding: Sequence[float]) -> VectorRecord:
    """The vector record for an approved answer; ``embedding`` is of ``answer.question``."""
    return VectorRecord(
        id=answer.id,
        tenant_id=answer.tenant_id,
        kind=KnowledgeKind.VERIFIED_ANSWER,
        text=answer.question,
        embedding=tuple(embedding),
        metadata=freeze({QUESTION: answer.question, ANSWER: answer.answer}),
    )


def retrieved_verified_answer(hit: VectorHit, *, score: float) -> RetrievedChunk | None:
    """Turn a verified-answer hit into a result; ``None`` if the record is malformed."""
    question = str(hit.metadata.get(QUESTION) or hit.text).strip()
    answer = str(hit.metadata.get(ANSWER) or "").strip()
    if hit.kind is not KnowledgeKind.VERIFIED_ANSWER or not question or not answer:
        return None
    return RetrievedChunk(
        id=hit.id,
        text=verified_answer_text(question, answer),
        score=score,
        kind=KnowledgeKind.VERIFIED_ANSWER,
        title=question,
        metadata=hit.metadata,
    )
