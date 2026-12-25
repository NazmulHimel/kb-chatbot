"""Ask the questions, grade the answers and save each one at once.

A run can stop at any time (the daily limit, Ctrl+C, a crash) and continue later with the
same command. An answer is only kept if the language model was there for every step of it.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kbbot.core.config import BACKEND_DIR, Settings
from kbbot.core.container import Container
from kbbot.core.errors import LLMOutputInvalid, LLMUnavailable, RateLimited
from kbbot.domain.models import SQLResult, utcnow
from tests.eval import judge as judge_module
from tests.eval.dataset import (
    KNOWLEDGE_DIR,
    NOW,
    QUESTIONS_FILE,
    SHOP_SEED,
    Category,
    EvalQuestion,
    run_reference,
)
from tests.eval.judge import Judge, reference_text
from tests.eval.pacing import PacedLLM
from tests.eval.results import Record, Run
from tests.eval.scoring import same_result
from tests.eval.world import Answer, ask, evidence_found

#: Asked first, to estimate the rest: one of each category.
MEASURED = 3
SAVED_ROWS = 20
RETRY_AFTER_S = 20.0


class OutageError(Exception):
    """The language model is not there (its limit, or the network): stop and continue later."""

    def __init__(self, llm: PacedLLM, detail: str) -> None:
        super().__init__(detail)
        self.model = llm.model_name
        self.blocked_for = llm.transport.blocked_for
        self.detail = detail


# --------------------------------------------------------------------------- settings


def _digest(paths: Sequence[Path], extra: str = "") -> str:
    """Of the contents, whatever the line ends."""
    digest = hashlib.sha256(extra.encode())
    for path in sorted(paths):
        digest.update(path.name.encode())
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:12]


def run_config(settings: Settings, *, judge_model: str) -> dict[str, Any]:
    """What an answer or a grade depends on. No secrets: this is saved in the result file."""
    source = BACKEND_DIR / "src" / "kbbot"
    return {
        "model": settings.llm.model,
        "temperature": settings.llm.temperature,
        "embedding": settings.embedding.model_name,
        **{f"rag.{k}": v for k, v in settings.rag.model_dump(mode="json").items()},
        **{f"sql.{k}": v for k, v in settings.sql.model_dump(mode="json").items()},
        **{f"chat.{k}": v for k, v in settings.chat.model_dump(mode="json").items()},
        "code": _digest([*source.rglob("*.py"), *source.rglob("*.jinja")]),
        "questions": _digest([QUESTIONS_FILE, *KNOWLEDGE_DIR.glob("*.md")], f"{SHOP_SEED} {NOW}"),
        **judge_config(judge_model),
    }


def judge_config(model: str) -> dict[str, Any]:
    return {"judge": f"{model}, rubric {_digest([Path(judge_module.__file__)])}"}


def in_order(questions: Sequence[EvalQuestion]) -> list[EvalQuestion]:
    """One of each category first, then the order of the file."""
    first = [next((q for q in questions if q.category is c), None) for c in Category]
    head = [q for q in first if q is not None]
    return [*head, *(q for q in questions if q not in head)]


# --------------------------------------------------------------------------- one question


@dataclass(slots=True, kw_only=True)
class Evaluation:
    """Grades one question at a time."""

    container: Container
    llm: PacedLLM
    judge_llm: PacedLLM
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    async def answer(self, question: EvalQuestion) -> Record:
        """Ask it (after its history) and grade what needs no judge; :class:`OutageError`."""
        answer, waited_ms = await self._ask(question)
        result: SQLResult | None = None
        if question.sql:
            path = self.container.settings.db.shop_db_path
            result = await run_reference(path, question.sql)
        usage = answer.details.get("usage", {})
        times = answer.details.get("timings_ms", {})
        record = Record(
            category=question.category,
            question=" / ".join((*question.history, question.question)),
            answerable=question.answerable,
            answer=answer.text,
            answered=answer.answered,
            error=answer.error,
            route=answer.route,
            standalone_question=answer.details.get("standalone_question"),
            sql=answer.sql,
            sql_error=answer.details.get("sql_error"),
            rows=[list(row) for row in answer.rows[:SAVED_ROWS]],
            total_ms=_without(times.get("total"), waited_ms),
            first_token_ms=_without(times.get("first_token"), waited_ms),
            waited_ms=round(waited_ms),
            llm_calls=usage.get("llm_calls", 0),
            tokens=usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0),
            retrieval_hit=(
                evidence_found(question, answer.passages) if question.evidence else None
            ),
            sql_correct=(
                same_result(question.sql, result.rows, answer.rows)
                if question.sql and result is not None
                else None
            ),
            reference=reference_text(question, result),
            sources=_sources(answer),
        )
        _grade_without_judge(record)
        return record

    async def judge(self, question: EvalQuestion, record: Record) -> None:
        """Fill in ``correct`` and ``reason``; :class:`OutageError`."""
        if _grade_without_judge(record):
            return
        self.judge_llm.reset()
        try:
            verdict = await Judge(self.judge_llm).grade(
                question,
                reference=record.reference,
                answer=record.answer,
                sources=record.sources,
            )
        except LLMOutputInvalid as exc:
            record.reason = f"The judge gave no usable verdict: {exc.message}"
            return
        except (LLMUnavailable, RateLimited) as exc:
            if self.judge_llm.refused:
                record.reason = f"The judge refused it: {exc.message}"
                return
            raise OutageError(self.judge_llm, exc.message) from exc
        record.correct, record.reason = verdict.correct, verdict.reason

    async def _ask(self, question: EvalQuestion) -> tuple[Answer, float]:
        """The answer and the milliseconds in it that were spent waiting for the limits."""
        problem: str | None = None
        for attempt in (1, 2):
            self.llm.reset()
            conversation: str | None = None
            answer, waited = Answer(), 0.0
            for text in (*question.history, question.question):
                before = self.llm.transport.waited_s
                conversation, answer = await ask(self.container, text, conversation)
                waited = self.llm.transport.waited_s - before
                if problem := self._outage(answer):
                    break
            else:
                return answer, waited * 1000
            if attempt == 1 and self.llm.transport.blocked_for is None:
                await self.sleep(RETRY_AFTER_S)  # perhaps only a dropped connection
                continue
            break
        raise OutageError(self.llm, problem or "no answer")

    def _outage(self, answer: Answer) -> str | None:
        if self.llm.outage is not None:
            return self.llm.outage.message
        # A stream that breaks in the middle is only visible in the answer.
        codes = (LLMUnavailable.code, RateLimited.code)
        return "the answer broke off" if answer.error in codes and not self.llm.refused else None


def _without(ms: float | None, waited_ms: float) -> float | None:
    return None if ms is None else round(max(0.0, ms - waited_ms), 1)


def _sources(answer: Answer) -> list[str]:
    """What the bot could take facts from, for the judge."""
    rows = [dict(zip(answer.columns, row, strict=True)) for row in answer.rows[:SAVED_ROWS]]
    return [*answer.passages, *([f"Shop data: {rows}"] if answer.sql else [])]


def _grade_without_judge(record: Record) -> bool:
    if record.error is not None:
        record.correct, record.reason = False, f"The answer broke off: {record.error}"
    elif not record.answered:
        record.correct = not record.answerable
        record.reason = 'Said "I don\'t know"'
    return record.correct is not None


# --------------------------------------------------------------------------- the whole run


@dataclass(slots=True, kw_only=True)
class Progress:
    """Tells what is happening, and after the first questions how long it will take."""

    write: Callable[[str], None]
    clock: Callable[[], float]
    bot: PacedLLM
    judge: PacedLLM

    def estimate(self, *, done: int, left: int, seconds: float, tokens: int) -> str:
        """``done`` questions took ``seconds`` and ``tokens``; ``left`` are to come."""
        minutes = seconds / done * left / 60
        if per_minute := self.bot.transport.token_limit:
            # The first questions are faster: they use up what a minute allows.
            minutes = max(minutes, tokens / done * left / per_minute)
        lines = [f"About {max(1, round(minutes))} minutes for the other {left} questions."]
        for role, llm in (("bot", self.bot), ("judge", self.judge)):
            transport = llm.transport
            if transport.requests_limit is None or transport.requests_left is None:
                continue
            needed = round(transport.requests / done * left)
            line = (
                f"The {role} ({llm.model_name}) needs about {needed} requests; "
                f"{transport.requests_left} of {transport.requests_limit} a day are left."
            )
            if needed > transport.requests_left:
                line += " That is not enough for today: the run will stop and can be continued."
            lines.append(line)
        return "\n".join(lines)


async def run_questions(
    evaluation: Evaluation,
    questions: Sequence[EvalQuestion],
    run: Run,
    path: Path,
    progress: Progress,
    *,
    limit: int | None = None,
) -> OutageError | None:
    """Answer and judge what is still open, at most ``limit`` new questions.

    Returns why it stopped early, or None. If only the judge is out, the bot goes on: the
    answers are judged when the run is continued.
    """
    judge_out: OutageError | None = None

    async def judge(question: EvalQuestion, record: Record) -> None:
        nonlocal judge_out
        if judge_out is None:
            try:
                await evaluation.judge(question, record)
            except OutageError as exc:
                judge_out = exc

    def save() -> None:
        run.updated_at = utcnow()
        run.save(path)

    def tell(question: EvalQuestion, record: Record) -> None:
        verdict = {True: "right", False: "WRONG", None: "not judged"}[record.correct]
        progress.write(f"{len(run.records):>3}  {verdict:<10}  {question.id}")

    ordered = in_order(questions)
    for question in ordered:
        record = run.records.get(question.id)
        if record is not None and record.correct is None:
            await judge(question, record)
            save()
            tell(question, record)

    unasked = [q for q in ordered if q.id not in run.records]
    todo = unasked[:limit]
    started = progress.clock()
    for number, question in enumerate(todo, start=1):
        try:
            record = await evaluation.answer(question)
        except OutageError as exc:
            return exc
        run.records[question.id] = record
        save()  # the bot's part is not lost if the judge fails
        await judge(question, record)
        save()
        tell(question, record)
        if number == MEASURED and (left := len(unasked) - number):
            seconds = progress.clock() - started
            tokens = sum(run.records[q.id].tokens for q in todo[:number])
            progress.write(
                progress.estimate(done=number, left=left, seconds=seconds, tokens=tokens)
            )
    return judge_out
