"""A whole run over the real pipeline; only the embedder and the provider are fakes."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

from kbbot.core.config import LLMSettings, Settings
from kbbot.core.container import Container
from kbbot.domain.models import KnowledgeKind, utcnow
from tests.eval.dataset import TENANT, EvalQuestion, load_questions
from tests.eval.judge import RUBRIC, Verdict
from tests.eval.pacing import PacedLLM, PacedTransport
from tests.eval.results import Record, Run
from tests.eval.runner import (
    Evaluation,
    OutageError,
    Progress,
    _digest,
    in_order,
    run_config,
    run_questions,
)
from tests.eval.world import eval_settings, evidence_found, open_world
from tests.fakes import FakeEmbedder
from tests.helpers import isolated_settings

QUESTIONS = {q.id: q for q in load_questions()}
YESTERDAY = """SELECT COUNT(*) AS n, 'x' AS more FROM orders
WHERE order_date >= date('now', '-1 day') AND order_date < date('now')"""
DAILY_LIMIT = httpx.Response(429, headers={"retry-after": "864"})


class Provider:
    """Answers like Groq. ``answers`` are taken by the kind of call; the last one stays."""

    def __init__(self) -> None:
        self.answers: dict[str, list[str]] = {
            "route": ['{"route": "rag", "reason": "test"}'],
            "rewrite": ['{"question": "How much is express delivery?"}'],
            "sql": [json.dumps({"reasoning": "count", "sql": YESTERDAY})],
            "answer": ["It is ৳120 [1]."],
            "judge": ['{"reason": "fine", "missing": [], "wrong": [], "correct": true}'],
        }
        self.calls: list[str] = []
        self.bodies: list[str] = []
        self.fail: Callable[[str], httpx.Response | None] = lambda kind: None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        kind = self.kind(body)
        if (failure := self.fail(kind)) is not None:
            return httpx.Response(failure.status_code, headers=failure.headers)
        self.calls.append(kind)
        self.bodies.append(body["messages"][-1]["content"])
        answers = self.answers[kind]
        text = answers.pop(0) if len(answers) > 1 else answers[0]
        usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
        head = {"id": "1", "created": 1, "model": "m"}
        if not body.get("stream"):
            message = {"role": "assistant", "content": text}
            choice = {"index": 0, "message": message, "finish_reason": "stop"}
            return httpx.Response(200, json={**head, "choices": [choice], "usage": usage})
        delta = {"index": 0, "delta": {"content": text}, "finish_reason": None}
        chunks = [{**head, "choices": [delta]}, {**head, "choices": [], "usage": usage}]
        lines = [f"data: {json.dumps(c)}\n\n" for c in chunks]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text="".join([*lines, "data: [DONE]\n\n"]),
        )

    @staticmethod
    def kind(body: dict[str, Any]) -> str:
        if body.get("stream"):
            return "answer"
        system = " ".join(m["content"] for m in body["messages"] if m["role"] == "system")
        if RUBRIC in system:
            return "judge"
        for kind, field in (("route", "RouteChoice"), ("rewrite", "StandaloneQuestion")):
            if field in system:
                return kind
        return "sql"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def world(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[Container]:
    """Built once: the tests swap only the language model."""
    settings = isolated_settings(tmp_path_factory.mktemp("settings"))
    folder = tmp_path_factory.mktemp("world")
    embedder = FakeEmbedder(settings.vector.dim)
    async with open_world(settings, folder, llm=llm_for(Provider()), embedder=embedder) as built:
        yield built


def llm_for(provider: Provider) -> PacedLLM:
    transport = PacedTransport(httpx.MockTransport(provider))
    return PacedLLM(LLMSettings(max_retries=0), transport=transport)


class Harness:
    """A run of some questions with a scripted provider."""

    def __init__(self, world: Container, path: Path) -> None:
        self.provider = Provider()
        self.path = path
        self.lines: list[str] = []
        self.slept: list[float] = []
        self.world = world
        self.run = Run(name="t", started_at=utcnow(), updated_at=utcnow(), config={})

    async def go(
        self, *ids: str, limit: int | None = None, bot: PacedLLM | None = None
    ) -> OutageError | None:
        """As a new process would: everything but the file is new."""
        bot, judge = bot or llm_for(self.provider), llm_for(self.provider)
        self.world.llm = bot

        async def sleep(seconds: float) -> None:
            self.slept.append(seconds)

        return await run_questions(
            Evaluation(container=self.world, llm=bot, judge_llm=judge, sleep=sleep),
            [QUESTIONS[i] for i in ids],
            self.run,
            self.path,
            Progress(write=self.lines.append, clock=lambda: 0.0, bot=bot, judge=judge),
            limit=limit,
        )

    def saved(self, question: str) -> Record:
        return Run.load(self.path).records[question]


@pytest.fixture
def harness(world: Container, tmp_path: Path) -> Harness:
    return Harness(world, tmp_path / "run.json")


@pytest.mark.asyncio(loop_scope="module")
async def test_a_document_question(harness: Harness) -> None:
    assert await harness.go("rag-delivery-charge") is None

    record = harness.saved("rag-delivery-charge")
    assert (record.answer, record.answered, record.route) == ("It is ৳120 [1].", True, "rag")
    assert (record.correct, record.reason) == (True, "fine")
    assert record.sql_correct is None
    assert record.retrieval_hit is any("costs ৳120." in s for s in record.sources)
    assert record.tokens == 110 * record.llm_calls
    assert record.total_ms is not None
    task = json.loads(harness.provider.bodies[-1])
    assert task["reference"] == QUESTIONS["rag-delivery-charge"].answer
    assert task["sources"] == record.sources
    assert len(task["sources"]) == 5
    assert task["answer"] == "It is ৳120 [1]."


@pytest.mark.asyncio(loop_scope="module")
async def test_a_shop_question_runs_at_the_fixed_time(harness: Harness) -> None:
    harness.provider.answers["route"] = ['{"route": "sql", "reason": "test"}']
    await harness.go("sql-orders-yesterday")

    record = harness.saved("sql-orders-yesterday")
    assert record.rows == [[6, "x"]]
    assert record.sql_correct is True
    assert record.retrieval_hit is None
    assert '"COUNT(*)": 6' in record.reference or ": 6}" in record.reference


@pytest.mark.asyncio(loop_scope="module")
async def test_a_wrong_query_is_noticed_whatever_the_judge_says(harness: Harness) -> None:
    harness.provider.answers["route"] = ['{"route": "sql", "reason": "test"}']
    harness.provider.answers["sql"] = [
        json.dumps({"reasoning": "", "sql": "SELECT COUNT(*) FROM orders"})
    ]
    await harness.go("sql-orders-yesterday")
    record = harness.saved("sql-orders-yesterday")
    assert (record.sql_correct, record.correct) == (False, True)


@pytest.mark.asyncio(loop_scope="module")
async def test_i_dont_know_needs_no_judge(harness: Harness) -> None:
    harness.provider.answers["answer"] = ["NO_ANSWER"]
    await harness.go("rag-delivery-charge", "rag-unknown-job")

    assert harness.saved("rag-delivery-charge").correct is False
    assert harness.saved("rag-unknown-job").correct is True
    assert "judge" not in harness.provider.calls


@pytest.mark.asyncio(loop_scope="module")
async def test_an_invented_answer_is_judged(harness: Harness) -> None:
    harness.provider.answers["judge"] = [
        '{"reason": "invented", "missing": [], "wrong": ["a job page"], "correct": true}'
    ]
    await harness.go("rag-unknown-job")
    assert harness.saved("rag-unknown-job").correct is False  # it listed something wrong
    assert "do not have the answer" in harness.saved("rag-unknown-job").reference


@pytest.mark.asyncio(loop_scope="module")
async def test_a_follow_up_is_asked_in_the_same_conversation(harness: Harness) -> None:
    await harness.go("rag-express-follow-up")
    record = harness.saved("rag-express-follow-up")
    assert record.standalone_question == "How much is express delivery?"
    assert record.question == "Do you offer express delivery? / And how much is that?"
    assert harness.provider.calls.count("answer") == 2
    assert harness.provider.calls.count("judge") == 1


@pytest.mark.asyncio(loop_scope="module")
async def test_the_daily_limit_stops_the_run_and_the_next_one_continues(harness: Harness) -> None:
    ids = ("rag-delivery-charge", "rag-points-expire", "rag-laptop-warranty")
    harness.provider.fail = lambda kind: (
        DAILY_LIMIT if harness.provider.calls.count("answer") == 1 and kind != "judge" else None
    )
    stopped = await harness.go(*ids)

    assert stopped is not None
    assert stopped.blocked_for == 864
    assert harness.slept == []
    assert list(Run.load(harness.path).records) == [ids[0]]

    harness.provider.fail = lambda kind: None
    before = harness.saved(ids[0])
    assert await harness.go(*ids) is None
    assert sorted(Run.load(harness.path).records) == sorted(ids)
    assert harness.saved(ids[0]) == before  # not asked again
    assert harness.provider.calls.count("answer") == 3


@pytest.mark.asyncio(loop_scope="module")
async def test_an_outage_the_pipeline_hides_is_not_graded(harness: Harness) -> None:
    """Without the router's answer the bot searches the documents and still answers."""
    harness.provider.fail = lambda kind: DAILY_LIMIT if kind == "route" else None
    stopped = await harness.go("rag-delivery-charge")
    assert stopped is not None
    assert "answer" in harness.provider.calls
    assert harness.run.records == {}


@pytest.mark.asyncio(loop_scope="module")
async def test_a_short_outage_is_tried_once_more(harness: Harness) -> None:
    failures = [httpx.Response(503)]
    harness.provider.fail = lambda kind: failures.pop() if failures else None
    assert await harness.go("rag-delivery-charge") is None
    assert harness.slept == [20.0]
    assert harness.saved("rag-delivery-charge").error is None

    harness.provider.fail = lambda kind: httpx.Response(503)
    assert await harness.go("rag-points-expire") is not None
    assert harness.slept == [20.0, 20.0]


@pytest.mark.asyncio(loop_scope="module")
async def test_the_bots_own_failure_is_a_result(harness: Harness) -> None:
    harness.provider.answers["answer"] = [""]
    assert await harness.go("rag-delivery-charge") is None
    record = harness.saved("rag-delivery-charge")
    assert (record.error, record.correct) == ("llm-invalid-output", False)


@pytest.mark.asyncio(loop_scope="module")
async def test_without_the_judge_the_bot_goes_on(harness: Harness) -> None:
    ids = ("rag-delivery-charge", "rag-points-expire")
    harness.provider.fail = lambda kind: DAILY_LIMIT if kind == "judge" else None
    stopped = await harness.go(*ids)
    assert stopped is not None
    assert [harness.saved(i).correct for i in ids] == [None, None]

    harness.provider.fail = lambda kind: None
    harness.provider.calls.clear()
    assert await harness.go(*ids) is None
    assert harness.provider.calls == ["judge", "judge"]
    assert [harness.saved(i).correct for i in ids] == [True, True]


@pytest.mark.asyncio(loop_scope="module")
async def test_waiting_for_the_limit_is_not_the_bots_time(harness: Harness) -> None:
    async def wait(seconds: float) -> None:
        await asyncio.sleep(0.3)
        bot.transport.waited_s += 0.3 - seconds  # the transport adds what it asked for

    transport = PacedTransport(httpx.MockTransport(harness.provider), sleep=wait)
    bot = PacedLLM(LLMSettings(max_retries=0), transport=transport)
    refusals = [httpx.Response(429, headers={"retry-after": "5"})]
    harness.provider.fail = lambda kind: refusals.pop() if refusals else None
    await harness.go("rag-delivery-charge", bot=bot)

    record = harness.saved("rag-delivery-charge")
    assert record.waited_ms >= 300
    assert record.total_ms is not None
    assert 0 < record.total_ms < 250
    assert record.first_token_ms is not None
    assert record.first_token_ms <= record.total_ms


@pytest.mark.asyncio(loop_scope="module")
async def test_an_answer_is_saved_before_it_is_judged(harness: Harness) -> None:
    seen: list[bool | None] = []

    def look(kind: str) -> None:
        if kind == "judge":
            seen.append(harness.saved("rag-delivery-charge").correct)

    harness.provider.fail = look
    await harness.go("rag-delivery-charge")
    assert seen == [None]


@pytest.mark.asyncio(loop_scope="module")
async def test_the_bot_knows_the_shop_tables_and_examples(world: Container) -> None:
    """Without them it would still answer, only worse, and nobody would see why."""
    vector = await world.embedder.embed_query("orders")
    for kind, count in ((KnowledgeKind.SCHEMA, 7), (KnowledgeKind.SQL_EXAMPLE, 20)):
        hits = await world.vector_store.search_vector(vector, TENANT, [kind], 50)
        assert len(hits) >= count, kind


@pytest.mark.asyncio(loop_scope="module")
async def test_the_first_three_questions_give_an_estimate(harness: Harness) -> None:
    ids = [q.id for q in in_order(list(QUESTIONS.values()))][:4]
    assert [QUESTIONS[i].category for i in ids[:3]] == ["rag", "sql", "bangla"]
    await harness.go(*ids)
    assert "minutes for the other 1 questions" in harness.lines[3]

    harness.lines.clear()
    await harness.go(*ids, "rag-abroad", "rag-broken-screen", limit=1)
    assert len(harness.run.records) == 5
    assert len(harness.lines) == 1


@pytest.mark.asyncio(loop_scope="module")
async def test_measuring_only_three_gives_the_estimate_too(harness: Harness) -> None:
    ids = [q.id for q in in_order(list(QUESTIONS.values()))][:5]
    await harness.go(*ids, limit=3)
    assert len(harness.run.records) == 3
    assert "minutes for the other 2 questions" in harness.lines[3]


@pytest.mark.asyncio(loop_scope="module")
async def test_the_estimate_says_if_the_day_is_not_enough() -> None:
    llm = llm_for(Provider())
    llm.transport.requests, llm.transport.requests_limit, llm.transport.requests_left = 9, 100, 90
    progress = Progress(write=print, clock=lambda: 0.0, bot=llm, judge=llm_for(Provider()))
    text = progress.estimate(done=3, left=57, seconds=60, tokens=6000)
    assert "About 19 minutes for the other 57 questions" in text
    llm.transport.token_limit = 4000
    assert "About 28 minutes" in progress.estimate(done=3, left=57, seconds=60, tokens=6000)
    assert "about 171 requests; 90 of 100 a day are left. That is not enough" in text
    assert "not enough" not in progress.estimate(done=3, left=20, seconds=60, tokens=6000)


# --------------------------------------------------------------------------- the command


@pytest.fixture
def script() -> Any:
    path = Path(__file__).parents[2] / "scripts" / "eval.py"
    spec = importlib.util.spec_from_file_location("eval_script", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio(loop_scope="module")
async def test_a_run_is_only_continued_with_the_same_settings(
    script: Any, settings: Settings, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "a.json"

    def open_run(changed: Settings, *extra: str) -> Run | None:
        args = script.parse_args(["--results", str(tmp_path), "run", "a", *extra])
        found: Run | None = script.open_run(args, path, changed)
        return found

    new = open_run(settings)
    assert new is not None
    new.records["x"] = Record(
        category="rag", question="?", answerable=True, answer="!", answered=True, correct=True
    )
    new.save(path)
    assert open_run(settings) == new

    more = settings.model_copy(update={"rag": settings.rag.model_copy(update={"top_k": 7})})
    assert open_run(more) is None
    assert "- rag.top_k: 30 -> 7" in capsys.readouterr().out
    assert open_run(more, "--rejudge", "--judge-model", "other") is None

    assert open_run(settings, "--judge-model", "other") is None
    assert "add --rejudge" in capsys.readouterr().out
    again = open_run(settings, "--judge-model", "other", "--rejudge")
    assert again is not None
    assert again.records["x"].correct is None
    assert again.config["judge"].startswith("other,")


@pytest.mark.asyncio(loop_scope="module")
async def test_the_result_file_has_no_secret() -> None:
    settings = Settings(_env_file=None, llm=LLMSettings(api_key="very-secret"))  # type: ignore
    assert "very-secret" not in json.dumps(run_config(settings, judge_model="j"))


@pytest.mark.asyncio(loop_scope="module")
async def test_a_world_is_never_built_over_existing_files(
    settings: Settings, tmp_path: Path
) -> None:
    (tmp_path / "app.db").touch()
    with pytest.raises(ValueError, match="not empty"):
        async with open_world(
            settings, tmp_path, llm=llm_for(Provider()), embedder=FakeEmbedder(settings.vector.dim)
        ):
            pass


def test_a_verdict_with_objections_is_never_right() -> None:
    def verdict(**changes: Any) -> bool:
        values = {"reason": "", "missing": [], "wrong": [], "correct": True}
        return Verdict.model_validate(values | changes).strict().correct

    assert verdict()
    assert not verdict(missing=["x"])
    assert not verdict(wrong=["x"])
    assert not verdict(correct=False)


def test_the_questions_of_the_runner_are_those_of_the_file() -> None:
    questions: list[EvalQuestion] = list(QUESTIONS.values())
    assert sorted(q.id for q in in_order(questions)) == sorted(QUESTIONS)


def test_a_change_of_the_code_changes_the_settings(tmp_path: Path) -> None:
    file = tmp_path / "a.py"
    file.write_bytes(b"a = 1\n")
    before = _digest([file])
    file.write_bytes(b"a = 1\r\n")
    assert _digest([file]) == before  # git may change the line ends
    file.write_bytes(b"a = 2\n")
    assert _digest([file]) != before

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert re.fullmatch("[0-9a-f]{12}", run_config(settings, judge_model="j")["code"])


def test_no_database_of_the_user_is_used(tmp_path: Path) -> None:
    """With the settings of a real installation, every file is in the evaluation's folder."""
    own = eval_settings(Settings(_env_file=None), tmp_path)  # type: ignore[call-arg]
    assert own.db.app_db_url.endswith(f"{tmp_path.as_posix()}/app.db")
    for path in (own.db.shop_db_path, own.vector.sqlite_path, own.ingestion.upload_dir):
        assert path.parent == tmp_path


def test_all_the_evidence_must_be_found() -> None:
    question = QUESTIONS["rag-air-conditioner"]
    first, second = question.evidence
    assert evidence_found(question, ["x", f"a {first} b", second])
    assert not evidence_found(question, [first])
    assert not evidence_found(question, [])
