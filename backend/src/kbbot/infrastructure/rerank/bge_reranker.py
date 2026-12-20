"""RerankerPort implementations: BAAI/bge-reranker-v2-m3 cross-encoder, or a no-op."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol

import structlog

from kbbot.core.errors import ServiceUnavailable
from kbbot.domain.models import RetrievedChunk
from kbbot.infrastructure.embedding.device import DeviceSetting, resolve_device

log = structlog.get_logger(__name__)


class CrossEncoderModel(Protocol):
    """The part of ``sentence_transformers.CrossEncoder`` this adapter uses."""

    def predict(self, sentences: list[tuple[str, str]], **kwargs: Any) -> Any: ...


CrossEncoderFactory = Callable[[str, str, str], CrossEncoderModel]


def _load_cross_encoder(model_name: str, device: str, cache_dir: str) -> CrossEncoderModel:
    try:
        from sentence_transformers import CrossEncoder
    except ImportError as exc:  # pragma: no cover - depends on the optional "ml" extra
        raise ServiceUnavailable(
            "The local models are not installed (sentence-transformers is missing). "
            "Run: .\\tasks.ps1 install-ml"
        ) from exc
    model: CrossEncoderModel = CrossEncoder(model_name, device=device, cache_folder=cache_dir)
    return model


class NoOpReranker:
    """Keeps the retrieval order; used when ``rag.use_reranker`` is false."""

    async def rerank(
        self, query: str, candidates: Sequence[RetrievedChunk], top_n: int
    ) -> list[RetrievedChunk]:
        return list(candidates[: max(top_n, 0)])


class BgeReranker:
    """Scores (query, passage) pairs with a cross-encoder and keeps the best ``top_n``."""

    def __init__(
        self,
        *,
        model_name: str = "BAAI/bge-reranker-v2-m3",
        device: DeviceSetting = "auto",
        cache_dir: Path,
        batch_size: int = 16,
        model_factory: CrossEncoderFactory = _load_cross_encoder,
    ) -> None:
        self._model_name = model_name
        self._device_setting = device
        self._cache_dir = cache_dir
        self._batch_size = batch_size
        self._factory = model_factory
        self._model: CrossEncoderModel | None = None
        self._lock = threading.Lock()

    def _get_model(self) -> CrossEncoderModel:
        with self._lock:
            if self._model is None:
                self._cache_dir.mkdir(parents=True, exist_ok=True)
                device = resolve_device(self._device_setting)
                self._model = self._factory(self._model_name, device, str(self._cache_dir))
                log.info("rerank.model_loaded", model=self._model_name, device=device)
            return self._model

    def _score(self, query: str, texts: list[str]) -> list[float]:
        scores = self._get_model().predict(
            [(query, text) for text in texts], batch_size=self._batch_size, show_progress_bar=False
        )
        return [float(s) for s in scores]

    async def rerank(
        self, query: str, candidates: Sequence[RetrievedChunk], top_n: int
    ) -> list[RetrievedChunk]:
        if not candidates or top_n <= 0:
            return []
        started = time.perf_counter()
        scores = await asyncio.to_thread(self._score, query, [c.chunk.text for c in candidates])
        ranked = sorted(
            (replace(c, score=s) for c, s in zip(candidates, scores, strict=True)),
            key=lambda c: c.score,
            reverse=True,
        )
        log.info(
            "rerank.done",
            candidates=len(candidates),
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        return ranked[:top_n]
