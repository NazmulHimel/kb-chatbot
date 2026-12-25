"""The file a run writes, the numbers made from it, and the comparison of two runs."""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field

from tests.eval.dataset import EVAL_DIR, Category

RESULTS_DIR = EVAL_DIR / "results"


class Record(BaseModel):
    """One question of a run: what the bot did and how it was graded."""

    model_config = ConfigDict(extra="forbid")

    # The question, so that a result can be read without the questions of that day.
    category: Category
    question: str
    answerable: bool
    # What the bot did
    answer: str
    answered: bool  # False: "I don't know", or broken off
    error: str | None = None
    route: str | None = None
    standalone_question: str | None = None
    sql: str | None = None
    sql_error: str | None = None
    rows: list[list[Any]] = Field(default_factory=list)
    total_ms: float | None = None
    first_token_ms: float | None = None
    waited_ms: float = 0  # for the provider's limits; not part of the times above
    llm_calls: int = 0
    tokens: int = 0
    # Grades. None: does not apply to this question, or (correct) not judged yet
    retrieval_hit: bool | None = None
    sql_correct: bool | None = None
    correct: bool | None = None
    reason: str | None = None
    #: For the judge, so that answers can be judged again without asking the bot again.
    reference: str = ""
    sources: list[str] = Field(default_factory=list)


class Run(BaseModel):
    """A result file. ``config`` is what must be equal for the run to be continued."""

    model_config = ConfigDict(extra="forbid")

    name: str
    started_at: datetime
    updated_at: datetime
    commit: str | None = None
    config: dict[str, Any]
    records: dict[str, Record] = Field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> Self:
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, path: Path) -> None:
        """Written next to the file first: a crash never leaves half a file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_suffix(".tmp")
        text = json.dumps(self.model_dump(mode="json"), ensure_ascii=False, indent=1) + "\n"
        draft.write_bytes(text.encode())
        os.replace(draft, path)


def differences(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """``key: old -> new`` for every value that differs."""
    keys = [*old, *(k for k in new if k not in old)]
    return [f"{k}: {old.get(k)} -> {new.get(k)}" for k in keys if old.get(k) != new.get(k)]


# --------------------------------------------------------------------------- numbers


def percentile(values: Iterable[float], share: float) -> float | None:
    """Nearest rank: a time that was really measured."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)] if ordered else None


class Rate(BaseModel):
    """``yes`` of ``total``."""

    yes: int
    total: int

    @classmethod
    def of(cls, values: Iterable[bool | None]) -> Self:
        known = [v for v in values if v is not None]
        return cls(yes=sum(known), total=len(known))

    @property
    def share(self) -> float | None:
        return self.yes / self.total if self.total else None

    def __str__(self) -> str:
        return (
            f"{100 * self.yes / self.total:.0f}% ({self.yes}/{self.total})" if self.total else "-"
        )


def _dont_know(record: Record) -> bool | None:
    return None if record.error else not record.answered


#: In the order of the report. A higher rate is better, except where it says "wrongly".
RATES: Mapping[str, Callable[[Sequence[Record]], Rate]] = {
    "Correct": lambda rs: Rate.of(r.correct for r in rs),
    "  English, documents": lambda rs: Rate.of(r.correct for r in rs if r.category is Category.RAG),
    "  English, shop data": lambda rs: Rate.of(r.correct for r in rs if r.category is Category.SQL),
    "  Bangla": lambda rs: Rate.of(r.correct for r in rs if r.category is Category.BANGLA),
    "Passages found": lambda rs: Rate.of(r.retrieval_hit for r in rs),
    "Query result right": lambda rs: Rate.of(r.sql_correct for r in rs),
    '"I don\'t know", rightly': lambda rs: Rate.of(_dont_know(r) for r in rs if not r.answerable),
    '"I don\'t know", wrongly': lambda rs: Rate.of(_dont_know(r) for r in rs if r.answerable),
    "Broken off": lambda rs: Rate.of(r.error is not None for r in rs),
}


def _times(records: Sequence[Record], share: float) -> dict[str, float | None]:
    done = [r for r in records if r.error is None]
    return {
        "Whole answer": percentile((r.total_ms for r in done if r.total_ms is not None), share),
        "First word": percentile(
            (r.first_token_ms for r in done if r.first_token_ms is not None), share
        ),
    }


def _seconds(ms: float | None) -> str:
    return "-" if ms is None else f"{ms / 1000:.1f} s"


# --------------------------------------------------------------------------- texts


def report(run: Run, *, expected: int | None = None) -> str:
    """The numbers of one run and every question that went wrong."""
    records = list(run.records.values())
    lines = [f"{run.name}: {len(records)} questions" + (f" of {expected}" if expected else "")]
    if unjudged := sum(r.correct is None for r in records):
        lines.append(f"{unjudged} not judged yet: they are missing in the numbers for Correct.")
    lines += ["", *(f"{name:<28}{rate(records)}" for name, rate in RATES.items())]
    for share, label in ((0.5, "median"), (0.95, "p95")):
        lines += [
            f"{f'{name}, {label}':<28}{_seconds(value)}"
            for name, value in _times(records, share).items()
        ]
    if records:
        calls = sum(r.llm_calls for r in records) / len(records)
        tokens = sum(r.tokens for r in records) / len(records)
        lines.append(f"{'Per question':<28}{calls:.1f} model calls, {tokens:,.0f} tokens")
    if wrong := {i: r for i, r in run.records.items() if r.correct is False}:
        lines += ["", f"Wrong ({len(wrong)}):"]
        for i, r in wrong.items():
            lines += [f"- {i}: {r.question}", f"    answer: {_short(r.answer)}"]
            lines.append(f"    {_diagnosis(r)}")
    return "\n".join(lines)


def _diagnosis(r: Record) -> str:
    facts = [f"route {r.route}"]
    if r.retrieval_hit is not None:
        facts.append("passages found" if r.retrieval_hit else "passages NOT found")
    if r.sql_correct is not None:
        facts.append("query result right" if r.sql_correct else "query result WRONG")
    if r.standalone_question and r.standalone_question != r.question:
        facts.append(f'rewritten to "{_short(r.standalone_question)}"')
    return "; ".join(facts) + (f". {_short(r.reason)}" if r.reason else "")


def _short(text: str, limit: int = 200) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def compare(old: Run, new: Run) -> str:
    """Both runs over the questions that both have judged, and every question that changed."""
    common = [
        i
        for i, r in old.records.items()
        if i in new.records and r.correct is not None and new.records[i].correct is not None
    ]
    before, after = ([run.records[i] for i in common] for run in (old, new))
    lines = [f"{old.name} -> {new.name}, over the {len(common)} questions both have judged"]
    left_out = len(set(old.records) | set(new.records)) - len(common)
    if left_out:
        lines.append(f"{left_out} questions are only in one of them, or not judged: left out.")
    changed = differences(old.config, new.config)
    lines += ["", "Settings that differ:" if changed else "Same settings, code and questions."]
    lines += [f"- {line}" for line in changed]
    if old.config.get("questions") != new.config.get("questions"):
        lines.append("The questions, documents or shop data differ: compare with care.")
    if old.config.get("judge") != new.config.get("judge"):
        lines.append("The judge differs: a change in Correct may come from it.")

    lines += ["", f"{'':<28}{'before':>15}{'after':>15}{'change':>12}"]
    for name, rate in RATES.items():
        a, b = rate(before), rate(after)
        change = (
            "" if a.share is None or b.share is None else f"{100 * (b.share - a.share):+.0f} pts"
        )
        lines.append(f"{name:<28}{a!s:>15}{b!s:>15}{change:>12}")
    for share, label in ((0.5, "median"), (0.95, "p95")):
        olds, news = _times(before, share), _times(after, share)
        for name, a_ms in olds.items():
            b_ms = news[name]
            change = "" if a_ms is None or b_ms is None else f"{(b_ms - a_ms) / 1000:+.1f} s"
            lines.append(
                f"{f'{name}, {label}':<28}{_seconds(a_ms):>15}{_seconds(b_ms):>15}{change:>12}"
            )

    flipped = [i for i in common if old.records[i].correct != new.records[i].correct]
    for title, now in (("Wrong now, right before", False), ("Right now, wrong before", True)):
        ids = [i for i in flipped if new.records[i].correct is now]
        lines += ["", f"{title} ({len(ids)}):"]
        for i in ids:
            record = new.records[i]
            lines += [f"- {i}: {record.question}", f"    {_diagnosis(record)}"]
    lines += [
        "",
        "The model does not answer the same way every time. To see how many questions change by "
        "chance, compare two runs with the same settings.",
    ]
    return "\n".join(lines)
