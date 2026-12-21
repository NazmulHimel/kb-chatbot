"""EmbedderPort with BAAI/bge-m3 (sentence-transformers), loaded lazily on first use."""

from __future__ import annotations

import asyncio
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

import structlog

from kbbot.core.errors import ServiceUnavailable, ValidationFailed
from kbbot.infrastructure.embedding.device import DeviceSetting, resolve_device

log = structlog.get_logger(__name__)


class EncoderModel(Protocol):
    """The part of ``SentenceTransformer`` this adapter uses."""

    def encode(
        self,
        inputs: list[str],
        /,
        *,
        batch_size: int,
        normalize_embeddings: bool,
        convert_to_numpy: bool,
        show_progress_bar: bool,
    ) -> Any: ...


ModelFactory = Callable[[str, str, str], EncoderModel]


def _load_sentence_transformer(model_name: str, device: str, cache_dir: str) -> EncoderModel:
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:  # pragma: no cover - depends on the optional "ml" extra
        raise ServiceUnavailable(
            "The local models are not installed (sentence-transformers is missing). "
            "Run: .\\tasks.ps1 install-ml"
        ) from exc
    model: EncoderModel = SentenceTransformer(model_name, device=device, cache_folder=cache_dir)
    return model


class _LRU:
    """Tiny thread-safe LRU cache for query vectors."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._items: OrderedDict[str, list[float]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> list[float] | None:
        with self._lock:
            value = self._items.get(key)
            if value is not None:
                self._items.move_to_end(key)
            return value

    def put(self, key: str, value: list[float]) -> None:
        if self._size <= 0:
            return
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._size:
                self._items.popitem(last=False)


class BgeM3Embedder:
    """Dense bge-m3 embeddings, L2-normalised so dot product equals cosine similarity."""

    def __init__(
        self,
        *,
        model_name: str = "BAAI/bge-m3",
        dimension: int = 1024,
        device: DeviceSetting = "auto",
        batch_size: int = 16,
        cache_dir: Path,
        query_cache_size: int = 1024,
        model_factory: ModelFactory = _load_sentence_transformer,
    ) -> None:
        self._model_name = model_name
        self._dimension = dimension
        self._device_setting = device
        self._batch_size = batch_size
        self._cache_dir = cache_dir
        self._factory = model_factory
        self._model: EncoderModel | None = None
        self._load_lock = threading.Lock()
        self._queries = _LRU(query_cache_size)

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def loaded(self) -> bool:
        """True once the model has been loaded."""
        return self._model is not None

    def _get_model(self) -> EncoderModel:
        with self._load_lock:
            if self._model is None:
                device = resolve_device(self._device_setting)
                started = time.perf_counter()
                self._cache_dir.mkdir(parents=True, exist_ok=True)
                self._model = self._factory(self._model_name, device, str(self._cache_dir))
                log.info(
                    "embedding.model_loaded",
                    model=self._model_name,
                    device=device,
                    duration_ms=round((time.perf_counter() - started) * 1000, 2),
                )
            return self._model

    def _encode(self, texts: list[str]) -> list[list[float]]:
        vectors = self._get_model().encode(
            texts,
            batch_size=self._batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        result = [[float(v) for v in row] for row in vectors]
        if result and len(result[0]) != self._dimension:
            raise ValidationFailed(
                f"{self._model_name} returned {len(result[0])} dimensions, "
                f"expected {self._dimension} (check vector.dim)"
            )
        return result

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        started = time.perf_counter()
        vectors = await asyncio.to_thread(self._encode, list(texts))
        log.info(
            "embedding.documents",
            count=len(texts),
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        cached = self._queries.get(text)
        if cached is not None:
            return list(cached)
        (vector,) = await asyncio.to_thread(self._encode, [text])
        self._queries.put(text, vector)
        return list(vector)

    async def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        found = {text: self._queries.get(text) for text in texts}
        missing = [text for text, vector in found.items() if vector is None]
        if missing:
            vectors = await asyncio.to_thread(self._encode, missing)
            for text, vector in zip(missing, vectors, strict=True):
                self._queries.put(text, vector)
                found[text] = vector
        return [list(found[text] or ()) for text in texts]
