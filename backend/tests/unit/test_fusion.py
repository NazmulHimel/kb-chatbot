import random

import pytest

from kbbot.application.retrieval.fusion import FusedHit, reciprocal_rank_fusion
from kbbot.domain.models import KnowledgeKind, VectorHit


def hit(item_id: str, score: float = 0.5, kind: KnowledgeKind = KnowledgeKind.CHUNK) -> VectorHit:
    return VectorHit(id=item_id, kind=kind, score=score, text=f"text {item_id}")


def hits(*ids: str) -> list[VectorHit]:
    return [hit(i) for i in ids]


def ids(fused: list[FusedHit]) -> list[str]:
    return [f.id for f in fused]


def test_a_single_list_keeps_its_order_and_scores_by_rank() -> None:
    fused = reciprocal_rank_fusion([hits("a", "b", "c")], k=60)
    assert ids(fused) == ["a", "b", "c"]
    assert [f.score for f in fused] == pytest.approx([1 / 61, 1 / 62, 1 / 63])
    assert [f.ranks for f in fused] == [(1,), (2,), (3,)]


def test_items_found_by_both_lists_rise_to_the_top() -> None:
    vector, keyword = hits("a", "b", "c"), hits("c", "d")
    fused = reciprocal_rank_fusion([vector, keyword], k=60)
    # c: 1/63 + 1/61 > a: 1/61; b and d tie on 1/62 -> the earlier list (vector) first.
    assert ids(fused) == ["c", "a", "b", "d"]
    assert fused[0].score == pytest.approx(1 / 63 + 1 / 61)
    assert fused[0].ranks == (3, 1)
    assert fused[-1].ranks == (None, 2)


def test_k_trades_a_single_top_rank_against_agreement() -> None:
    # x is 1st in one list and 10th in the other; y is 2nd in both.
    vector = hits("x", "y", *[f"v{i}" for i in range(8)])
    keyword = hits("p", "y", *[f"k{i}" for i in range(7)], "x")
    assert ids(reciprocal_rank_fusion([vector, keyword], k=0))[0] == "x"  # 1 + 1/10 > 1/2 + 1/2
    assert ids(reciprocal_rank_fusion([vector, keyword], k=60))[0] == "y"  # agreement wins


def test_ties_are_broken_by_best_rank_then_by_the_earlier_list() -> None:
    # Same votes (ranks 1 and 3) -> both best rank 1 -> "b" holds it in the earlier list.
    fused = reciprocal_rank_fusion([hits("b", "m", "a"), hits("a", "n", "b")])
    assert ids(fused) == ["b", "a", "m", "n"]
    assert fused[0].score == fused[1].score
    # Equal single votes: the earlier list wins, not the alphabet.
    assert ids(reciprocal_rank_fusion([hits("z"), hits("y")])) == ["z", "y"]
    # Equal score, different best rank (k=0: p = a = 1/1, b = 1/2 + 1/2): the better best
    # rank wins over the earlier list, so "a" (list 2, rank 1) beats "b" (list 1, rank 2).
    fused = reciprocal_rank_fusion([hits("p", "b"), hits("a", "b")], k=0)
    assert [f.score for f in fused] == [1.0, 1.0, 1.0]
    assert ids(fused) == ["p", "a", "b"]


def test_equal_votes_give_equal_scores_in_any_list_order() -> None:
    lists = [hits("a", "b", "c"), hits("b", "c", "a"), hits("c", "a", "b")]
    fused = reciprocal_rank_fusion(lists)
    assert len({f.score for f in fused}) == 1  # exact equality, not approx
    assert ids(fused) == ["a", "b", "c"]  # best rank 1 everywhere -> earliest list


def test_repeats_within_a_list_are_ignored() -> None:
    fused = reciprocal_rank_fusion([hits("a", "a", "b")], k=60)
    assert ids(fused) == ["a", "b"]
    assert fused[0].score == pytest.approx(1 / 61)
    assert fused[1].ranks == (2,)  # the repeat does not take a rank


def test_original_hits_are_kept_per_list() -> None:
    vector = [hit("a", score=0.91, kind=KnowledgeKind.VERIFIED_ANSWER)]
    keyword = [hit("b", score=7.5), hit("a", score=3.2, kind=KnowledgeKind.VERIFIED_ANSWER)]
    a = next(f for f in reciprocal_rank_fusion([vector, keyword]) if f.id == "a")
    assert a.hit.score == 0.91  # first list that has it: the raw cosine
    assert [h.score if h else None for h in a.hits] == [0.91, 3.2]
    b = next(f for f in reciprocal_rank_fusion([vector, keyword]) if f.id == "b")
    assert b.hit.score == 7.5
    assert b.hits[0] is None


def test_limit_and_empty_inputs() -> None:
    assert ids(reciprocal_rank_fusion([hits("a", "b", "c")], limit=2)) == ["a", "b"]
    assert reciprocal_rank_fusion([]) == []
    assert reciprocal_rank_fusion([[], []]) == []


@pytest.mark.parametrize("kwargs", [{"k": -1}, {"limit": 0}])
def test_invalid_arguments(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError, match="must be"):
        reciprocal_rank_fusion([hits("a")], **kwargs)


def test_matches_a_naive_implementation() -> None:
    rng = random.Random(7)
    pool = [f"id{i}" for i in range(40)]
    for _ in range(200):
        lists = [rng.sample(pool, rng.randint(0, 15)) for _ in range(rng.randint(1, 4))]
        expected: dict[str, float] = {}
        for ranked in lists:
            for rank, item in enumerate(ranked, start=1):
                expected[item] = expected.get(item, 0.0) + 1 / (60 + rank)
        fused = reciprocal_rank_fusion([hits(*ranked) for ranked in lists])
        assert {f.id: f.score for f in fused} == pytest.approx(expected)
        scores = [f.score for f in fused]
        assert scores == sorted(scores, reverse=True)
