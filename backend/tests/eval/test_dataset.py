"""Checks of the evaluation's questions themselves. No model: part of the normal tests."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from kbbot.application.ingestion.chunker import StructureAwareChunker, passage_body
from kbbot.application.sql.schema_catalog import readable_columns
from kbbot.application.sql.validator import SQLValidator
from kbbot.core.config import RagSettings, SQLSettings
from kbbot.domain.models import ParsedDocument, Route, SQLResult
from kbbot.infrastructure.shop.examples import SHOP_EXAMPLES
from kbbot.infrastructure.shop.seed import TABLES
from kbbot.infrastructure.shop.sqlite_shop_db import SqliteShopDatabase
from tests.eval.dataset import (
    NOW,
    TENANT,
    Category,
    EvalQuestion,
    load_knowledge,
    load_questions,
    seed_eval_shop,
)

QUESTIONS = load_questions()
KNOWLEDGE = load_knowledge()
WITH_EVIDENCE = [q for q in QUESTIONS if q.evidence]
WITH_SQL = [q for q in QUESTIONS if q.sql]
UNKNOWN = [q for q in QUESTIONS if not q.answerable]

#: What the seed must produce. If this changes (a new Faker, a change in seed.py), check the
#: questions again; results from before the change cannot be compared with those after it.
SHOP_DIGEST = "890a632eff949954"


def by_id(questions: list[EvalQuestion]) -> Any:
    return pytest.mark.parametrize("question", questions, ids=lambda q: q.id)


@pytest.fixture(scope="module")
def shop_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("eval") / "shop.db"
    seed_eval_shop(path)
    return path


async def run(path: Path, sql: str) -> SQLResult:
    """As the bot's own queries run: validated, for the tenant, and at the fixed time."""
    settings = SQLSettings()
    shop = SqliteShopDatabase(path, row_limit=settings.row_limit)
    schema = {t.name: t for t in await shop.get_schema()}
    validator = SQLValidator(row_limit=settings.row_limit, timezone=settings.tz)
    query = validator.validate(sql, tenant_id=TENANT, tables=readable_columns(schema), now=NOW)
    return await shop.execute_readonly(query.sql, params=query.params)


def numbers(text: str) -> set[str]:
    """12,000 and ১২,০০০ are both 12000."""
    ascii_digits = "".join(
        str(unicodedata.digit(c)) if c.isdigit() else c for c in text.replace(",", "")
    )
    return set(re.findall(r"\d+", ascii_digits))


# --------------------------------------------------------------------------- the set


def test_there_are_sixty_questions() -> None:
    assert Counter(q.category for q in QUESTIONS) == {
        Category.RAG: 30,
        Category.SQL: 20,
        Category.BANGLA: 10,
    }
    assert Counter(q.route for q in QUESTIONS) == {
        Route.RAG: 30,
        Route.SQL: 23,
        Route.HYBRID: 1,
        None: 6,
    }
    prefix = {Category.RAG: "rag-", Category.SQL: "sql-", Category.BANGLA: "bn-"}
    assert all(q.id.startswith(prefix[q.category]) for q in QUESTIONS)


def test_nothing_is_asked_twice() -> None:
    asked = Counter((q.history, q.question.casefold()) for q in QUESTIONS)
    assert [key for key, count in asked.items() if count > 1] == []


def test_bangla_questions_are_in_bangla() -> None:
    bangla = re.compile(r"[\u0980-\u09ef]")  # without the sign ৳
    for q in QUESTIONS:
        written_in_bangla = bool(bangla.search(q.question))
        expected = q.category is Category.BANGLA and q.id != "bn-banglish-refund"
        assert written_in_bangla is expected, q.id


# --------------------------------------------------------------------------- documents


@pytest.fixture(scope="module")
def passages() -> list[str]:
    """The documents as the app cuts them with its default settings."""
    rag = RagSettings()
    chunker = StructureAwareChunker(chunk_size=rag.chunk_size, chunk_overlap=rag.chunk_overlap)
    return [
        passage_body(chunk.text)
        for name, text in KNOWLEDGE.items()
        for chunk in chunker.chunk(ParsedDocument(title=Path(name).stem, markdown=text))
    ]


@by_id(WITH_EVIDENCE)
def test_evidence_is_in_exactly_one_passage(question: EvalQuestion, passages: list[str]) -> None:
    for quote in question.evidence:
        assert sum(quote in passage for passage in passages) == 1, quote


@by_id(WITH_EVIDENCE)
def test_an_answer_has_no_number_from_elsewhere(question: EvalQuestion) -> None:
    known = numbers(" ".join((question.question, *question.evidence)))
    assert numbers(question.answer or "") <= known


@by_id(UNKNOWN)
def test_the_documents_do_not_answer_it(question: EvalQuestion) -> None:
    text = "\n".join(KNOWLEDGE.values()).casefold()
    for word in question.absent:
        assert not re.search(rf"(?<!\w){re.escape(word.casefold())}(?!\w)", text), word


def test_every_document_is_needed() -> None:
    quotes = [quote for q in QUESTIONS for quote in q.evidence]
    unused = [name for name, text in KNOWLEDGE.items() if not any(q in text for q in quotes)]
    assert unused == []


# --------------------------------------------------------------------------- shop data


@by_id(WITH_SQL)
async def test_a_reference_query_has_one_clear_result(
    question: EvalQuestion, shop_path: Path
) -> None:
    result = await run(shop_path, question.sql or "")
    assert result.rows
    assert not result.truncated
    # Nothing found, or 0, is also what many wrong queries give.
    assert all(value not in (None, 0, "") for row in result.rows for value in row)


@by_id([q for q in WITH_SQL if "LIMIT" in (q.sql or "")])
async def test_a_ranking_has_no_tie_at_its_end(question: EvalQuestion, shop_path: Path) -> None:
    match = re.fullmatch(
        r"SELECT (?P<rest>.+) ORDER BY (?P<by>.+) DESC LIMIT (?P<n>\d+)",
        " ".join((question.sql or "").split()),
    )
    assert match, "write it as SELECT … ORDER BY … DESC LIMIT n"
    ranked = await run(
        shop_path, f"SELECT {match['by']} AS rank_value, {match['rest']} ORDER BY 1 DESC"
    )
    values = [row[0] for row in ranked.rows]
    n = int(match["n"])
    assert values[n - 1] > values[n]


async def test_another_month_gives_another_number(shop_path: Path) -> None:
    """A bot that takes the wrong month must not be right by accident."""
    ids = {q.id: q.sql or "" for q in WITH_SQL}
    for name in ("sql-orders-september", "sql-cancelled-last-month", "sql-delivered-follow-up"):
        column = re.search(r"\w+_(date|at)", ids[name])
        table = re.search(r"FROM (\w+)", ids[name])
        assert column
        assert table
        months = await run(
            shop_path,
            f"SELECT strftime('%Y-%m', {column[0]}) AS month, COUNT(*) FROM {table[1]} "  # noqa: S608
            f"WHERE {column[0]} >= '2026-07-01' AND {column[0]} < '2026-12-01' GROUP BY month",
        )
        right = (await run(shop_path, ids[name])).rows[0][0]
        assert [count for _, count in months.rows].count(right) == 1, name


def test_the_bot_was_not_shown_the_answers() -> None:
    """The bot gets the shop's example queries; those questions would prove nothing."""

    def plain(text: str) -> str:
        return " ".join(re.findall(r"\w+", text.casefold()))

    shown = {plain(e.question) for e in SHOP_EXAMPLES}
    assert [q.id for q in QUESTIONS if plain(q.question) in shown] == []


def test_the_shop_data_is_the_same_everywhere(shop_path: Path) -> None:
    digest = hashlib.sha256()
    connection = sqlite3.connect(shop_path)
    try:
        for table in TABLES:
            for row in connection.execute(f"SELECT * FROM {table} ORDER BY id"):  # noqa: S608
                digest.update(repr(row).encode())
    finally:
        connection.close()
    assert digest.hexdigest()[:16] == SHOP_DIGEST


# --------------------------------------------------------------------------- the file format


def load(tmp_path: Path, *questions: Mapping[str, Any]) -> tuple[EvalQuestion, ...]:
    path = tmp_path / "questions.yaml"
    path.write_text(yaml.safe_dump({"questions": list(questions)}), encoding="utf-8")
    return load_questions(path)


GOOD = {"id": "rag-x", "category": "rag", "question": "Why?", "answer": "So.", "evidence": ["So"]}


def test_a_question_needs_one_kind_of_answer(tmp_path: Path) -> None:
    assert load(tmp_path, GOOD)[0].route is Route.RAG
    for change in (
        {"evidence": []},
        {"answer": None},
        {"absent": ["so"]},
        {"answer": None, "evidence": []},
        {"answr": "a typo"},
        {"id": "x"},
        {"category": "other"},
    ):
        with pytest.raises(ValidationError):
            load(tmp_path, GOOD | change)


def test_an_id_is_used_once(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="more than once: rag-x"):
        load(tmp_path, GOOD, GOOD | {"question": "How?"})
