"""Embedding and re-ranking ports."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from kbbot.domain.models import RetrievedChunk


class EmbedderPort(Protocol):
    """Turns text into dense vectors (normalised, so dot product = cosine)."""

    @property
    def dimension(self) -> int:
        """Length of every vector this embedder returns."""
        ...

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed passages for indexing."""
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Embed one search query."""
        ...

    async def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        """Like :meth:`embed_query` for each text, but computed together, which is faster."""
        ...


class RerankerPort(Protocol):
    """Re-orders retrieval candidates by relevance to the query."""

    async def rerank(
        self, query: str, candidates: Sequence[RetrievedChunk], top_n: int
    ) -> list[RetrievedChunk]:
        """Return at most ``top_n`` candidates, best first, with updated scores."""
        ...
