"""The numbers of a run and the comparison of two."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tests.eval.dataset import Category
from tests.eval.results import Rate, Record, Run, compare, percentile, report


def record(**changes: Any) -> Record:
    values: dict[str, Any] = {
        "category": Category.RAG,
        "question": "Why?",
        "answerable": True,
        "answer": "So.",
        "answered": True,
        "route": "rag",
        "total_ms": 1000.0,
        "first_token_ms": 500.0,
        "correct": True,
        "retrieval_hit": True,
    }
    return Record(**(values | changes))


def run(name: str, records: dict[str, Record], **config: Any) -> Run:
    now = datetime(2026, 12, 25, tzinfo=UTC)
    return Run(name=name, started_at=now, updated_at=now, config=config, records=records)


def line(text: str, start: str) -> str:
    return next(row for row in text.splitlines() if row.startswith(start)).split("  ")[-1].strip()


def test_percentile_is_a_measured_value() -> None:
    assert percentile([], 0.95) is None
    assert percentile([3], 0.95) == 3
    assert percentile(range(1, 101), 0.95) == 95
    assert percentile([5, 1, 3], 0.5) == 3


def test_a_rate_leaves_out_what_is_not_known() -> None:
    assert str(Rate.of([True, None, False, True])) == "67% (2/3)"
    assert str(Rate.of([None])) == "-"


def test_the_report_counts_each_rate_over_its_own_questions() -> None:
    text = report(
        run(
            "base",
            {
                "a": record(),
                "b": record(correct=False, retrieval_hit=False, reason="Too low", answer="৳60"),
                "c": record(answered=False, correct=False),
                "d": record(answerable=False, answered=False, retrieval_hit=None),
                "e": record(answerable=False, correct=False, retrieval_hit=None),
                "f": record(category=Category.SQL, sql_correct=True, retrieval_hit=None),
                "g": record(category=Category.BANGLA, sql_correct=False, correct=None),
                "h": record(error="internal-error", answered=False, correct=False, total_ms=9e5),
            },
        ),
        expected=60,
    )

    assert text.startswith("base: 8 questions of 60\n1 not judged yet")
    assert line(text, "Correct") == "43% (3/7)"
    assert line(text, "  English, documents") == "33% (2/6)"
    assert line(text, "  English, shop data") == "100% (1/1)"
    assert line(text, "  Bangla") == "-"
    assert line(text, "Passages found") == "80% (4/5)"
    assert line(text, "Query result right") == "50% (1/2)"
    assert line(text, '"I don\'t know", rightly') == "50% (1/2)"
    assert line(text, '"I don\'t know", wrongly') == "20% (1/5)"
    assert line(text, "Broken off") == "12% (1/8)"
    assert line(text, "Whole answer, p95") == "1.0 s"  # not that of the broken one
    assert "Wrong (4):" in text
    assert "answer: ৳60\n    route rag; passages NOT found. Too low" in text


def test_two_runs_are_compared_over_the_same_questions() -> None:
    before = run(
        "old",
        {
            "a": record(total_ms=1000.0),
            "b": record(correct=False),
            "c": record(),
            "only-old": record(correct=False),
            "unjudged": record(),
        },
        model="x",
        judge="j",
        questions="q",
    )
    after = run(
        "new",
        {
            "a": record(correct=False, reason="Says 60", total_ms=3000.0),
            "b": record(),
            "c": record(),
            "unjudged": record(correct=None),
        },
        model="y",
        judge="j",
        questions="q",
    )
    text = compare(before, after)

    assert "over the 3 questions both have judged\n2 questions are only in one" in text
    assert "- model: x -> y" in text
    assert "judge differs" not in text
    assert "compare with care" not in text
    assert line(text, "Correct") == "+0 pts"
    assert line(text, "Whole answer, p95") == "+2.0 s"
    assert "Wrong now, right before (1):\n- a: Why?\n    route rag; passages found. Says 60" in text
    assert "Right now, wrong before (1):\n- b: Why?" in text


def test_a_comparison_warns_if_the_measure_itself_changed() -> None:
    old, new = (run(n, {"a": record()}, judge=n, questions=n) for n in ("1", "2"))
    text = compare(old, new)
    assert "compare with care" in text
    assert "The judge differs" in text
    assert "Same settings" in compare(old, old)


def test_a_run_survives_the_file(tmp_path: Path) -> None:
    path = tmp_path / "new" / "x.json"
    saved = run("x", {"a": record(answer="১২০ টাকা", rows=[[1, None, "a"]])}, model="m")
    saved.save(path)
    assert Run.load(path) == saved
    assert "১২০ টাকা" in path.read_text(encoding="utf-8")
    assert [p.name for p in path.parent.iterdir()] == ["x.json"]


@pytest.mark.parametrize("category", list(Category))
def test_the_name_of_a_category_is_stable(category: Category) -> None:
    """Saved results are read back by these names."""
    assert category.value in {"rag", "sql", "bangla"}
