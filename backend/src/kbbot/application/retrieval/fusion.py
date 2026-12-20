"""Reciprocal Rank Fusion (RRF): merge ranked result lists into one ranking.

Each list votes ``1 / (k + rank)`` for every item it contains (rank starts at 1), and the
votes are added up. Only ranks matter, so lists with incomparable scores (cosine similarity
and BM25) can be merged without normalising them. A larger ``k`` flattens the curve: being in
several lists counts for more than being first in one. Cormack et al. (2009) use k = 60.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from kbbot.domain.models import VectorHit


@dataclass(frozen=True, slots=True, kw_only=True)
class FusedHit:
    """One item after fusion.

    ``hits`` and ``ranks`` have one entry per input list: the item's hit and 1-based rank in
    that list, or ``None`` when the list did not contain it. The original hits keep their own
    scores (e.g. the raw cosine similarity from vector search).
    """

    id: str
    score: float
    hits: tuple[VectorHit | None, ...]
    ranks: tuple[int | None, ...]

    @property
    def hit(self) -> VectorHit:
        """The item as found by the first list that contains it."""
        return next(h for h in self.hits if h is not None)

    @property
    def best_rank(self) -> int:
        return min(r for r in self.ranks if r is not None)


def reciprocal_rank_fusion(
    ranked_lists: Sequence[Sequence[VectorHit]],
    *,
    k: int = 60,
    limit: int | None = None,
) -> list[FusedHit]:
    """Fuse ``ranked_lists`` (each best first) into one list, best first.

    - Items are matched by ``id``. A repeat of an id within one list is ignored, and the
      items after it keep their ranks as if the repeat was not there.
    - Ties are broken by the better best rank, then by the earlier list holding that rank
      (pass the more trusted list first). Two items cannot share a rank in one list, so
      this is a total order: the result never depends on dict or set ordering.
    - ``limit`` keeps only the top items; ``None`` keeps all.
    """
    if k < 0:
        raise ValueError("k must be >= 0")
    if limit is not None and limit <= 0:
        raise ValueError("limit must be > 0")

    lists = len(ranked_lists)
    hits: dict[str, list[VectorHit | None]] = {}
    ranks: dict[str, list[int | None]] = {}
    for index, ranked in enumerate(ranked_lists):
        rank = 0
        for hit in ranked:
            if hit.id not in ranks:
                hits[hit.id] = [None] * lists
                ranks[hit.id] = [None] * lists
            elif ranks[hit.id][index] is not None:
                continue  # repeated within this list
            rank += 1
            hits[hit.id][index] = hit
            ranks[hit.id][index] = rank

    fused = [
        FusedHit(
            id=item_id,
            # fsum is exactly rounded, so equal votes give equal scores in any order.
            score=math.fsum(1 / (k + r) for r in item_ranks if r is not None),
            hits=tuple(hits[item_id]),
            ranks=tuple(item_ranks),
        )
        for item_id, item_ranks in ranks.items()
    ]
    fused.sort(key=_order)
    return fused if limit is None else fused[:limit]


def _order(item: FusedHit) -> tuple[float, int, int]:
    best = item.best_rank
    return (-item.score, best, item.ranks.index(best))
