"""Tests that download and run the real local models. Run with: pytest -m slow"""

import math
import os
from pathlib import Path

import pytest

from kbbot.core.config import get_settings
from kbbot.infrastructure.embedding.bge_m3 import BgeM3Embedder

pytestmark = pytest.mark.slow


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True)) / (
        math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    )


async def test_bge_m3_matches_bangla_and_english() -> None:
    pytest.importorskip("sentence_transformers")
    cache_dir = Path(os.environ.get("HF_HOME") or get_settings().hf_home)
    embedder = BgeM3Embedder(cache_dir=cache_dir)

    english, bangla_same, bangla_other = await embedder.embed_documents(
        [
            "How many days do I have to return an order?",
            "অর্ডার ফেরত দেওয়ার জন্য আমার কত দিন সময় আছে?",
            "আজকের আবহাওয়া খুব সুন্দর।",
        ]
    )

    assert len(english) == 1024
    assert cosine(english, bangla_same) > cosine(english, bangla_other)
