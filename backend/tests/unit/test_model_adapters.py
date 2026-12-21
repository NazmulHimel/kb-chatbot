"""Embedder and re-ranker adapters with fake models (the real models are @slow tests)."""

from pathlib import Path
from typing import Any

import pytest

from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import Chunk, RetrievedChunk
from kbbot.infrastructure.embedding import device as device_module
from kbbot.infrastructure.embedding.bge_m3 import BgeM3Embedder
from kbbot.infrastructure.rerank.bge_reranker import BgeReranker, NoOpReranker
from tests.fakes import FakeEmbedder, tokens


class FakeSentenceTransformer:
    def __init__(self, dimension: int) -> None:
        self.embedder = FakeEmbedder(dimension)
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def encode(self, sentences: list[str], **kwargs: Any) -> list[list[float]]:
        self.calls.append((sentences, kwargs))
        return [self.embedder.vector(s) for s in sentences]


class Factory:
    def __init__(self, model: Any) -> None:
        self.model = model
        self.loads: list[tuple[str, str, str]] = []

    def __call__(self, name: str, device: str, cache_dir: str) -> Any:
        self.loads.append((name, device, cache_dir))
        return self.model


def embedder(
    tmp_path: Path, factory: Factory, *, dimension: int = 8, cache: int = 4
) -> BgeM3Embedder:
    return BgeM3Embedder(
        dimension=dimension,
        device="cpu",
        batch_size=2,
        cache_dir=tmp_path / "hf",
        query_cache_size=cache,
        model_factory=factory,
    )


async def test_embedder_loads_lazily_once(tmp_path: Path) -> None:
    model = FakeSentenceTransformer(8)
    factory = Factory(model)
    emb = embedder(tmp_path, factory)
    assert not emb.loaded
    assert factory.loads == []

    vectors = await emb.embed_documents(["a b", "c d", "e"])
    await emb.embed_documents(["f"])

    assert emb.loaded
    assert factory.loads == [("BAAI/bge-m3", "cpu", str(tmp_path / "hf"))]
    assert (tmp_path / "hf").is_dir()
    assert len(vectors) == 3
    assert all(len(v) == emb.dimension == 8 for v in vectors)
    kwargs = model.calls[0][1]
    assert kwargs["normalize_embeddings"] is True
    assert kwargs["batch_size"] == 2
    assert await emb.embed_documents([]) == []


async def test_query_embeddings_are_cached(tmp_path: Path) -> None:
    model = FakeSentenceTransformer(8)
    emb = embedder(tmp_path, Factory(model), cache=2)

    first = await emb.embed_query("refund")
    first.append(99.0)  # callers cannot corrupt the cache
    again = await emb.embed_query("refund")
    assert len(again) == 8
    assert len(model.calls) == 1

    await emb.embed_query("b")
    await emb.embed_query("c")  # evicts "refund" (size 2)
    await emb.embed_query("refund")
    assert len(model.calls) == 4


async def test_many_queries_share_the_cache_and_are_computed_together(tmp_path: Path) -> None:
    model = FakeSentenceTransformer(8)
    emb = embedder(tmp_path, Factory(model), cache=8)
    refund = await emb.embed_query("refund")

    vectors = await emb.embed_queries(["b b", "refund", "c c c", "b b"])
    assert len(model.calls) == 2  # one call for the two new questions
    assert vectors[1] == refund
    assert vectors[0] == vectors[3] == await emb.embed_query("b b")
    assert vectors[2] == await emb.embed_query("c c c") != vectors[0]
    assert len(model.calls) == 2

    vectors[1].append(99.0)  # callers cannot corrupt the cache
    assert await emb.embed_queries(["refund"]) == [refund]
    assert await emb.embed_queries([]) == []
    assert len(model.calls) == 2  # still nothing computed again
    small = embedder(tmp_path, Factory(FakeSentenceTransformer(8)), cache=1)
    assert len(await small.embed_queries(["a", "b", "c"])) == 3  # more than the cache holds


async def test_dimension_mismatch_is_reported(tmp_path: Path) -> None:
    emb = embedder(tmp_path, Factory(FakeSentenceTransformer(4)), dimension=8)
    with pytest.raises(ValidationFailed, match=r"vector\.dim"):
        await emb.embed_query("x")


def test_device_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    assert device_module.resolve_device("cpu") == "cpu"
    assert device_module.resolve_device("cuda") == "cuda"
    import builtins

    real_import = builtins.__import__

    def no_torch(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "torch":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_torch)
    assert device_module.resolve_device("auto") == "cpu"


def candidate(text: str, score: float = 0.0) -> RetrievedChunk:
    return RetrievedChunk.from_chunk(
        Chunk(tenant_id="t", document_id="d", text=text, position=0), score=score
    )


class FakeCrossEncoder:
    def predict(self, sentences: list[tuple[str, str]], **kwargs: Any) -> list[float]:
        return [float(len(set(tokens(q)) & set(tokens(p)))) for q, p in sentences]


async def test_bge_reranker_orders_by_cross_encoder_score(tmp_path: Path) -> None:
    factory = Factory(FakeCrossEncoder())
    reranker = BgeReranker(device="cpu", cache_dir=tmp_path / "hf", model_factory=factory)
    ranked = await reranker.rerank(
        "refund policy days",
        [candidate("shipping times"), candidate("refund policy: 7 days"), candidate("refund")],
        top_n=2,
    )
    assert [c.text for c in ranked] == ["refund policy: 7 days", "refund"]
    assert ranked[0].score == 3.0
    assert factory.loads[0][0] == "BAAI/bge-reranker-v2-m3"
    assert await reranker.rerank("q", [], top_n=3) == []


async def test_noop_reranker_keeps_order() -> None:
    items = [candidate("a", 0.1), candidate("b", 0.9), candidate("c", 0.5)]
    assert await NoOpReranker().rerank("q", items, top_n=2) == items[:2]
