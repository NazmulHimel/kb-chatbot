"""Text-to-SQL: turn a question into a validated query, run it, and repair it if it fails.

1. **Context.** The question is embedded once and searched against the tenant's table cards
   (``kind=schema``) and SQL examples (``kind=sql_example``) at the same time.

   * **Tables:** schema hits count only if the table is still in the catalog (a dropped table's
     card can outlive it until the next full re-index). The tables they join to (one ``->``
     hop) are added, so a join target's columns are known. If no card is indexed yet, every
     catalogued table is shown, so a fresh install still works.
   * **Examples** (``origin=tenant``) are re-read from the app DB and used only if approved
     (ADR 0005: vectors can outlive or run ahead of their rows). The stored SQL is shown, so an
     admin's edit wins over the indexed copy.
   * **Patterns** (``origin=gretel``) are shown with their own schema, as technique only.

2. **Generate.** ``sql_generate`` (system) + the question, via ``complete_json``. An empty
   ``sql`` means the model judged the question unanswerable from the shop data:
   :class:`SQLNotAnswerable`, with its reason.
3. **Validate and run.** The validator scopes the query to the tenant and binds the shop's
   ``now`` (8.5); the shop adapter runs it read-only with a time limit.
4. **Repair.** If the validator refuses the query or the database rejects it, the model gets
   its SQL and the error (``sql_repair``) and tries again, at most ``max_retries`` times. Then
   the last error is raised.

The model never sees ``tenant_id`` or the rewritten SQL: errors quote its own query.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

import structlog
from pydantic import BaseModel, Field

from kbbot.application.sql.examples import CONTEXT, ORIGIN, ORIGIN_GRETEL, ORIGIN_TENANT, QUESTION
from kbbot.application.sql.examples import SQL as SQL_KEY
from kbbot.application.sql.schema_catalog import (
    TENANT_COLUMN,
    SchemaCatalog,
    is_sensitive,
    readable_columns,
)
from kbbot.application.sql.validator import SQLValidator
from kbbot.core.errors import SQLExecutionFailed, SQLNotAnswerable, UnsafeSQL, ValidationFailed
from kbbot.core.logging import log_step
from kbbot.domain.models import (
    KnowledgeKind,
    LLMMessage,
    ReviewStatus,
    SQLExample,
    SQLQuery,
    SQLResult,
    TableSchema,
    UsageCollector,
    VectorHit,
)
from kbbot.domain.ports import (
    ClockPort,
    EmbedderPort,
    KnowledgeRepository,
    LLMPort,
    ShopDatabasePort,
    VectorStorePort,
)
from kbbot.prompts import render_prompt

log = structlog.get_logger(__name__)

EXAMPLE_POOL_FACTOR = 5
NOT_ANSWERABLE = "The shop data cannot answer this question."


class GeneratedSQL(BaseModel):
    """What the model returns for ``sql_generate`` and ``sql_repair``."""

    sql: str = Field(default="", description="One SQLite SELECT query, or empty if impossible")
    tables: list[str] = Field(default_factory=list, description="Tables the query reads")
    reasoning: str = Field(default="", description="One short sentence")


@dataclass(frozen=True, slots=True, kw_only=True)
class QueryPattern:
    """A gretel example: a question and query over a foreign schema."""

    question: str
    sql: str
    context: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SQLContext:
    """What the SQL prompt shows besides the question."""

    tables: tuple[str, ...]  # table names, in prompt order
    cards: tuple[str, ...]  # their card texts
    examples: tuple[SQLExample, ...] = ()
    patterns: tuple[QueryPattern, ...] = ()
    private_columns: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class SQLAnswer:
    """The query that ran (validated, with its parameters and the model's reasoning).

    ``sql`` is the model's own query, without the tenant filter: the text to show to users
    and to keep as a few-shot example. ``query.sql`` is what was executed.
    """

    sql: str
    query: SQLQuery
    result: SQLResult
    attempts: int
    context: SQLContext


class GenerateSQL:
    """Answer a question with a tenant-scoped query on the shop database."""

    def __init__(
        self,
        *,
        llm: LLMPort,
        embedder: EmbedderPort,
        vectors: VectorStorePort,
        knowledge: KnowledgeRepository,
        catalog: SchemaCatalog,
        validator: SQLValidator,
        shop: ShopDatabasePort,
        clock: ClockPort,
        schema_top_k: int = 5,
        example_top_k: int = 4,
        pattern_top_k: int = 2,
        max_tables: int = 10,
        max_retries: int = 2,
        timeout_s: float = 5.0,
    ) -> None:
        if schema_top_k <= 0 or max_tables <= 0:
            raise ValueError("schema_top_k and max_tables must be > 0")
        if min(example_top_k, pattern_top_k, max_retries) < 0:
            raise ValueError("example_top_k, pattern_top_k and max_retries must be >= 0")
        self._llm = llm
        self._embedder = embedder
        self._vectors = vectors
        self._knowledge = knowledge
        self._catalog = catalog
        self._validator = validator
        self._shop = shop
        self._clock = clock
        self._schema_top_k = schema_top_k
        self._example_top_k = example_top_k
        self._pattern_top_k = pattern_top_k
        self._max_tables = max_tables
        self._max_retries = max_retries
        self._timeout_s = timeout_s

    async def execute(
        self, tenant_id: str, question: str, *, usage: UsageCollector | None = None
    ) -> SQLAnswer:
        """Raises :class:`SQLNotAnswerable`, or the last :class:`UnsafeSQL` /
        :class:`SQLExecutionFailed` once the repairs are used up."""
        question = question.strip()
        if not question:
            raise ValidationFailed("The question is empty")
        now = self._clock.now()
        schema = await self._catalog.tables()
        if not schema:
            raise SQLNotAnswerable("The shop database has no tables that can be queried.")
        with log_step("sql.context"):
            context = await self.context(tenant_id, question, schema)

        messages = [
            LLMMessage("system", self._system_prompt(context, now)),
            LLMMessage("user", question),
        ]
        attempt = 0
        while True:
            attempt += 1
            with log_step("sql.generate", attempt=attempt):
                draft = await self._llm.complete_json(
                    messages, GeneratedSQL, temperature=0.0, usage=usage
                )
            if not draft.sql.strip():
                log.info("sql.not_answerable", attempt=attempt)
                raise SQLNotAnswerable(draft.reasoning.strip() or NOT_ANSWERABLE)
            try:
                query = self._validator.validate(
                    draft.sql, tenant_id=tenant_id, tables=readable_columns(schema), now=now
                )
                with log_step("sql.execute", attempt=attempt):
                    result = await self._shop.execute_readonly(
                        query.sql, params=query.params, timeout_s=self._timeout_s
                    )
            except (UnsafeSQL, SQLExecutionFailed) as exc:
                error = _repair_hint(exc, self._timeout_s)
                log.warning("sql.attempt_failed", attempt=attempt, error=error, code=exc.code)
                if attempt > self._max_retries:
                    raise
                messages += [
                    LLMMessage("assistant", draft.model_dump_json()),
                    LLMMessage("user", render_prompt("sql_repair", sql=draft.sql, error=error)),
                ]
                continue
            log.info(
                "sql.done",
                attempts=attempt,
                tables=list(query.tables),
                rows=result.row_count,
                truncated=result.truncated,
            )
            query = replace(query, reasoning=draft.reasoning.strip() or None)
            return SQLAnswer(
                sql=draft.sql.strip(),
                query=query,
                result=result,
                attempts=attempt,
                context=context,
            )

    # ------------------------------------------------------------------ context

    async def context(
        self, tenant_id: str, question: str, schema: Mapping[str, TableSchema]
    ) -> SQLContext:
        """The tables, examples and patterns to show for ``question``."""
        query_vec = await self._embedder.embed_query(question)
        # Tenant examples and gretel patterns share one search: a deep pool lets each origin
        # fill its slots, and leaves room for unapproved or stale hits that get dropped.
        example_k = EXAMPLE_POOL_FACTOR * (self._example_top_k + self._pattern_top_k)
        schema_hits, example_hits = await asyncio.gather(
            self._vectors.search_vector(
                query_vec, tenant_id, [KnowledgeKind.SCHEMA], self._schema_top_k
            ),
            self._search_examples(query_vec, tenant_id, example_k),
        )
        cards = await self._cards(tenant_id, schema_hits, schema)
        examples = await self._examples(tenant_id, example_hits)
        patterns = _patterns(example_hits, self._pattern_top_k)
        private = tuple(
            f"{table}.{column.name}"
            for table in cards
            for column in schema[table].columns
            if column.name != TENANT_COLUMN and is_sensitive(table, column.name)
        )
        return SQLContext(
            tables=tuple(cards),
            cards=tuple(cards.values()),
            examples=examples,
            patterns=patterns,
            private_columns=private,
        )

    async def _search_examples(
        self, query_vec: Sequence[float], tenant_id: str, k: int
    ) -> list[VectorHit]:
        if k <= 0:
            return []
        return await self._vectors.search_vector(
            query_vec, tenant_id, [KnowledgeKind.SQL_EXAMPLE], k
        )

    async def _cards(
        self, tenant_id: str, hits: Sequence[VectorHit], schema: Mapping[str, TableSchema]
    ) -> dict[str, str]:
        """Card text by table: the found tables, then the tables they reference."""
        cards: dict[str, str] = {}
        for hit in hits:
            table = hit.metadata.get("table")
            if isinstance(table, str) and table in schema and table not in cards:
                cards[table] = hit.text
        if dropped := len(hits) - len(cards):
            log.warning("sql.stale_schema_hits", count=dropped)
        if not cards:  # nothing indexed yet: show every table
            log.warning("sql.schema_not_indexed", tenant_id=tenant_id)
            wanted = sorted(schema)[: self._max_tables]
        else:
            joined = sorted(
                {
                    target
                    for table in cards
                    for column in schema[table].columns
                    if column.references
                    and (target := column.references.split(".")[0]) in schema
                    and target not in cards
                }
            )
            wanted = joined[: max(0, self._max_tables - len(cards))]
        if wanted:
            for card in await self._catalog.cards(tenant_id, tables=wanted):
                cards[card.name] = card.text
        return cards

    async def _examples(self, tenant_id: str, hits: Sequence[VectorHit]) -> tuple[SQLExample, ...]:
        """Approved tenant examples, best first (their stored text, not the indexed copy)."""
        if self._example_top_k <= 0:
            return ()
        ids = [h.id for h in hits if h.metadata.get(ORIGIN) == ORIGIN_TENANT]
        if not ids:
            return ()
        stored = {e.id: e for e in await self._knowledge.get_sql_examples(tenant_id, ids)}
        approved = [
            example
            for i in ids
            if (example := stored.get(i)) is not None and example.status is ReviewStatus.APPROVED
        ]
        if dropped := len(ids) - len(approved):
            log.info("sql.examples_skipped", count=dropped)
        return tuple(approved[: self._example_top_k])

    def _system_prompt(self, context: SQLContext, now: datetime) -> str:
        local = now.astimezone(self._validator.timezone)
        return render_prompt(
            "sql_generate",
            today=local.strftime("%A %Y-%m-%d"),
            time=local.strftime("%H:%M"),
            timezone=str(self._validator.timezone),
            tables=context.cards,
            private_columns=context.private_columns,
            examples=context.examples,
            patterns=context.patterns,
            row_limit=self._validator.row_limit,
        )


def _patterns(hits: Sequence[VectorHit], limit: int) -> tuple[QueryPattern, ...]:
    patterns: list[QueryPattern] = []
    for hit in hits:
        if len(patterns) >= limit:
            break
        meta = hit.metadata
        if meta.get(ORIGIN) != ORIGIN_GRETEL:
            continue
        question, sql, context = meta.get(QUESTION), meta.get(SQL_KEY), meta.get(CONTEXT)
        if isinstance(question, str) and isinstance(sql, str) and isinstance(context, str):
            patterns.append(QueryPattern(question=question, sql=sql, context=context))
    return tuple(patterns)


def _repair_hint(error: UnsafeSQL | SQLExecutionFailed, timeout_s: float) -> str:
    """The error as the model should see it."""
    if isinstance(error, SQLExecutionFailed):
        if error.timed_out:
            return f"The query ran longer than {timeout_s:g} s. Write a simpler, faster query."
        return error.detail or error.message
    return error.message
