"""How a verified answer is stored in the vector store, and read back by retrieval.

The **question** is the indexed text: vector search then compares the user's question with
it (so the raw cosine is a meaningful "same question?" score for the short-circuit) and BM25
matches its words. The answer is copied into the metadata for inspection only: retrieval
reads the answer from the app DB. The learning loop (Prompt 10) writes records with
:func:`verified_answer_record`; retrieval builds results with
:func:`retrieved_verified_answer`.
"""

from __future__ import annotations

from collections.abc import Sequence

from kbbot.domain.models import (
    KnowledgeKind,
    RetrievedChunk,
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


def retrieved_verified_answer(answer: VerifiedAnswer, *, score: float) -> RetrievedChunk:
    """A result built from the app DB row, never from the vector metadata alone.

    Approval and the vector live in two SQLite files, so a failure between the two writes can
    leave a vector behind for an answer that is pending or rejected. Retrieval therefore
    looks every hit up and only serves approved answers.
    """
    return RetrievedChunk(
        id=answer.id,
        text=verified_answer_text(answer.question, answer.answer),
        score=score,
        kind=KnowledgeKind.VERIFIED_ANSWER,
        title=answer.question,
        metadata=freeze({QUESTION: answer.question, "approvals": answer.approvals}),
    )
