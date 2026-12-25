"""The evaluation's questions and its fixed world: documents, shop data and time.

Everything a right answer depends on is fixed, so that two runs can be compared: the
documents are in ``knowledge/``, the shop database is seeded with :data:`SHOP_SEED` and
:data:`NOW`, and the app's clock must stand at :data:`NOW` ("last month" is always November
2026). ``questions.yaml`` explains its fields.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from functools import cached_property
from pathlib import Path
from typing import Self
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from kbbot.application.sql.schema_catalog import readable_columns
from kbbot.application.sql.validator import SQLValidator
from kbbot.core.config import SQLSettings
from kbbot.domain.models import Route, SQLResult
from kbbot.infrastructure.shop.seed import seed_shop_database
from kbbot.infrastructure.shop.sqlite_shop_db import SqliteShopDatabase

EVAL_DIR = Path(__file__).parent
KNOWLEDGE_DIR = EVAL_DIR / "knowledge"
QUESTIONS_FILE = EVAL_DIR / "questions.yaml"
TENANT = "demo"
SHOP_SEED = 42
#: The time at which the shop data ends; Sunday evening in the shop.
NOW = datetime(2026, 12, 20, 18, 0, tzinfo=ZoneInfo("Asia/Dhaka"))


class Category(StrEnum):
    RAG = "rag"
    SQL = "sql"
    BANGLA = "bangla"


class EvalQuestion(BaseModel):
    """One question and what a right answer needs."""

    # Lists stay lists in YAML, but nobody may change a loaded question.
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    id: str = Field(pattern=r"^(rag|sql|bn)-[a-z0-9-]+$")
    category: Category
    question: str = Field(min_length=1)
    history: tuple[str, ...] = ()
    answer: str | None = Field(default=None, min_length=1)
    evidence: tuple[str, ...] = ()
    sql: str | None = Field(default=None, min_length=1)
    absent: tuple[str, ...] = ()
    note: str | None = None

    @model_validator(mode="after")
    def _one_kind_of_answer(self) -> Self:
        if bool(self.answer) != bool(self.evidence):
            raise ValueError("answer and evidence belong together")
        if bool(self.absent) == bool(self.evidence or self.sql):
            raise ValueError("give either absent, or evidence and/or sql")
        return self

    @property
    def answerable(self) -> bool:
        """False if "I don't know" is the right answer."""
        return not self.absent

    @cached_property
    def route(self) -> Route | None:
        """The sources it needs; None if nothing has the answer, where any route may say so."""
        if self.evidence and self.sql:
            return Route.HYBRID
        if self.sql:
            return Route.SQL
        return Route.RAG if self.evidence else None


class _File(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: tuple[EvalQuestion, ...]


def load_questions(path: Path = QUESTIONS_FILE) -> tuple[EvalQuestion, ...]:
    """All questions in the order of the file; ``ValueError`` if two share an id."""
    questions = _File.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))).questions
    ids = [q.id for q in questions]
    if twice := sorted({i for i in ids if ids.count(i) > 1}):
        raise ValueError(f"Used more than once: {', '.join(twice)}")
    return questions


def load_knowledge(folder: Path = KNOWLEDGE_DIR) -> Mapping[str, str]:
    """The Markdown documents by file name."""
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.md"))}


def seed_eval_shop(path: Path) -> None:
    """Create the evaluation's shop database at ``path``, which must not exist yet."""
    seed_shop_database(path, seed=SHOP_SEED, today=NOW.date())


async def run_reference(path: Path, sql: str) -> SQLResult:
    """Run a query as the bot's own run: validated, for the tenant, and at the fixed time."""
    settings = SQLSettings()
    shop = SqliteShopDatabase(path, row_limit=settings.row_limit)
    schema = {t.name: t for t in await shop.get_schema()}
    validator = SQLValidator(row_limit=settings.row_limit, timezone=settings.tz)
    query = validator.validate(sql, tenant_id=TENANT, tables=readable_columns(schema), now=NOW)
    return await shop.execute_readonly(query.sql, params=query.params)
