"""SQL few-shot examples: how they sit in the vector store, and how they are loaded.

Two origins share ``kind=sql_example``:

* **tenant** examples are :class:`SQLExample` rows in the app DB, written for the tenant's own
  shop schema: the hand-written ones loaded here and, from Prompt 10, those learned from
  feedback. Only approved ones are indexed. SQL generation (8.6) must re-read every hit from
  the app DB (ADR 0005) and skip anything not approved, as retrieval does for verified answers.
* **gretel** examples come from ``gretelai/synthetic_text_to_sql``: questions about *other*
  schemas, kept only as patterns (joins, window functions, CTEs). They live only in the vector
  store, with their own ``CREATE TABLE`` statements in the metadata, and must never be
  presented as queries for the shop schema.

The indexed text is the **question** in both cases, so search compares the user's question
with the example's question. The SQL goes into the metadata.
"""

from __future__ import annotations

import random
import re
import uuid
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any, Protocol

import structlog

from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import (
    KnowledgeKind,
    ReviewStatus,
    SQLExample,
    VectorRecord,
    freeze,
    utcnow,
)
from kbbot.domain.ports import EmbedderPort, KnowledgeRepository, VectorStorePort

log = structlog.get_logger(__name__)

GRETEL_DATASET = "gretelai/synthetic_text_to_sql"
# The dataset has no e-commerce domain; these are the closest of its 100 domains.
DEFAULT_GRETEL_DOMAINS = ("retail", "fashion retail", "fashion", "logistics", "beauty industry")
GRETEL_TASK_TYPES = frozenset({"analytics and reporting", "data retrieval"})
MAX_CONTEXT_CHARS = 2000

ORIGIN = "origin"
ORIGIN_TENANT = "tenant"
ORIGIN_GRETEL = "gretel"
QUESTION = "question"
SQL = "sql"
CONTEXT = "context"
DOMAIN = "domain"
COMPLEXITY = "complexity"

_SEED_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "kbbot:sql-example-seed")
_READ_QUERY = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
# Functions and syntax of other dialects: such an example would teach SQL that SQLite rejects.
_OTHER_DIALECTS = re.compile(
    r"\b(date_sub|date_add|dateadd|datediff|datepart|date_trunc|date_format|str_to_date|"
    r"timestampdiff|now|curdate|getdate|extract|year|quarter|month|week|weekday|dayofweek|day|"
    r"last_day|to_char|to_date|isnull|len)"
    r"\s*\(|\binterval\b|\bilike\b|::|\btop\s+\d",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- records


def sql_example_record(example: SQLExample, embedding: Sequence[float]) -> VectorRecord:
    """The vector record of an approved tenant example; ``embedding`` is of its question."""
    return VectorRecord(
        id=example.id,
        tenant_id=example.tenant_id,
        kind=KnowledgeKind.SQL_EXAMPLE,
        text=example.question,
        embedding=tuple(embedding),
        metadata=freeze({ORIGIN: ORIGIN_TENANT, QUESTION: example.question, SQL: example.sql}),
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class GretelExample:
    """A question/SQL pair over a foreign schema, used as a query pattern."""

    id: int
    question: str
    sql: str
    context: str  # the example's own CREATE TABLE statements
    domain: str
    complexity: str


def gretel_vector_prefix(tenant_id: str) -> str:
    return f"gretel:{tenant_id}:"


def gretel_vector_id(tenant_id: str, example_id: int) -> str:
    return f"{gretel_vector_prefix(tenant_id)}{example_id}"


def gretel_record(
    tenant_id: str, example: GretelExample, embedding: Sequence[float]
) -> VectorRecord:
    return VectorRecord(
        id=gretel_vector_id(tenant_id, example.id),
        tenant_id=tenant_id,
        kind=KnowledgeKind.SQL_EXAMPLE,
        text=example.question,
        embedding=tuple(embedding),
        metadata=freeze(
            {
                ORIGIN: ORIGIN_GRETEL,
                QUESTION: example.question,
                SQL: example.sql,
                CONTEXT: example.context,
                DOMAIN: example.domain,
                COMPLEXITY: example.complexity,
            }
        ),
    )


# --------------------------------------------------------------------------- gretel rows


def _create_statements(context: str) -> str:
    parts = [p.strip() for p in context.split(";")]
    return "\n".join(f"{p};" for p in parts if p[:6].upper() == "CREATE")


def gretel_example(row: Mapping[str, Any], *, domains: Iterable[str]) -> GretelExample | None:
    """A usable example from a dataset row, or None.

    Kept: rows of the wanted domains whose task is reporting or retrieval, with one read-only
    statement free of other dialects' functions and a schema of at most 2,000 characters.
    """
    domain = str(row.get("domain") or "").strip().lower()
    if domain not in {d.lower() for d in domains}:
        return None
    if str(row.get("sql_task_type") or "").strip().lower() not in GRETEL_TASK_TYPES:
        return None
    question = " ".join(str(row.get("sql_prompt") or "").split())
    sql = str(row.get("sql") or "").strip().rstrip(";").strip()
    context = _create_statements(str(row.get("sql_context") or ""))
    if not question or not _READ_QUERY.match(sql) or ";" in sql or _OTHER_DIALECTS.search(sql):
        return None
    if not context or len(context) > MAX_CONTEXT_CHARS:
        return None
    try:
        example_id = int(row["id"])
    except (KeyError, TypeError, ValueError):
        return None
    return GretelExample(
        id=example_id,
        question=question,
        sql=sql,
        context=context,
        domain=domain,
        complexity=str(row.get("sql_complexity") or "other").strip() or "other",
    )


def select_gretel_examples(
    rows: Iterable[Mapping[str, Any]],
    *,
    limit: int,
    domains: Iterable[str] = DEFAULT_GRETEL_DOMAINS,
    seed: int = 42,
) -> list[GretelExample]:
    """Up to ``limit`` usable examples, spread across SQL complexities.

    Half the dataset is "basic SQL"; taking the complexities in turn means even a small limit
    teaches joins, aggregations, subqueries, window functions and CTEs. The result depends only
    on the rows and ``seed``, not on their order, and a larger limit keeps every example of a
    smaller one. Repeated questions keep the row with the lowest id.
    """
    wanted = tuple(domains)
    unique: dict[str, GretelExample] = {}
    for row in rows:
        example = gretel_example(row, domains=wanted)
        if example is None:
            continue
        key = example.question.casefold()
        if key not in unique or example.id < unique[key].id:
            unique[key] = example
    buckets: dict[str, list[GretelExample]] = defaultdict(list)
    for example in unique.values():
        buckets[example.complexity].append(example)
    rng = random.Random(seed)  # noqa: S311 - reproducible sampling, not security
    queues: list[deque[GretelExample]] = []
    for name in sorted(buckets):
        bucket = sorted(buckets[name], key=lambda e: e.id)
        rng.shuffle(bucket)
        queues.append(deque(bucket))
    picked: list[GretelExample] = []
    while queues and len(picked) < limit:
        for queue in list(queues):
            if len(picked) == limit:
                break
            picked.append(queue.popleft())
            if not queue:
                queues.remove(queue)
    return picked


# --------------------------------------------------------------------------- import


class ExampleSeed(Protocol):
    """A hand-written example for the tenant's schema; ``key`` names it across runs."""

    @property
    def key(self) -> str: ...

    @property
    def question(self) -> str: ...

    @property
    def sql(self) -> str: ...


def seed_example_id(tenant_id: str, key: str) -> str:
    """The same id on every run, so loading again updates instead of duplicating."""
    return str(uuid.uuid5(_SEED_NAMESPACE, f"{tenant_id}:{key}"))


@dataclass(frozen=True, slots=True)
class SqlExampleImport:
    added: int = 0  # new approved examples
    updated: int = 0  # reset to the shipped text by --force
    kept: int = 0  # already there and approved: re-indexed as stored (admin edits stay)
    set_aside: int = 0  # pending or rejected by an admin: left alone and kept out of the index
    gretel: int = 0  # pattern examples indexed
    gretel_removed: int = 0  # patterns of an earlier load that are no longer selected


class ImportSqlExamples:
    """Load hand-written examples (as approved ``SQLExample`` rows) and gretel patterns.

    Running it again is safe. Hand-written examples have fixed ids: a missing one is added,
    an approved one is re-indexed as stored, and one an admin has set aside (pending or
    rejected) is left alone and removed from the index. ``force`` resets them all to the
    shipped text, approved.

    Vectors are written before the rows. A crash in between leaves vectors without rows,
    which SQL generation skips, and the next run adds the rows.
    """

    def __init__(
        self,
        *,
        knowledge: KnowledgeRepository,
        embedder: EmbedderPort,
        vectors: VectorStorePort,
        batch_size: int = 32,
    ) -> None:
        self._knowledge = knowledge
        self._embedder = embedder
        self._vectors = vectors
        self._batch_size = max(1, batch_size)

    async def execute(
        self,
        tenant_id: str,
        *,
        seeds: Sequence[ExampleSeed] = (),
        gretel: Sequence[GretelExample] | None = None,
        force: bool = False,
    ) -> SqlExampleImport:
        """``gretel`` replaces the tenant's pattern set; None leaves the indexed one alone."""
        if len({s.key for s in seeds}) != len(seeds):
            raise ValidationFailed("Hand-written examples need unique keys")
        index: list[SQLExample] = []
        save: list[SQLExample] = []
        set_aside: list[str] = []
        added = updated = 0
        for seed in seeds:
            example_id = seed_example_id(tenant_id, seed.key)
            current = await self._knowledge.get_sql_example(tenant_id, example_id)
            if current is None:
                new = SQLExample(
                    id=example_id,
                    tenant_id=tenant_id,
                    question=seed.question,
                    sql=seed.sql,
                    status=ReviewStatus.APPROVED,
                )
                save.append(new)
                index.append(new)
                added += 1
            elif force and (
                (current.question, current.sql, current.status)
                != (seed.question, seed.sql, ReviewStatus.APPROVED)
            ):
                reset = replace(
                    current,
                    question=seed.question,
                    sql=seed.sql,
                    status=ReviewStatus.APPROVED,
                    edited=False,
                    updated_at=utcnow(),
                )
                save.append(reset)
                index.append(reset)
                updated += 1
            elif current.status is ReviewStatus.APPROVED:
                index.append(current)
            else:
                set_aside.append(current.id)

        patterns_in = list(gretel or ())
        texts = [e.question for e in index] + [g.question for g in patterns_in]
        vectors = await self._embed(texts)
        own, patterns = vectors[: len(index)], vectors[len(index) :]
        records = [sql_example_record(e, v) for e, v in zip(index, own, strict=True)]
        records += [
            gretel_record(tenant_id, g, v) for g, v in zip(patterns_in, patterns, strict=True)
        ]
        if set_aside:
            await self._vectors.delete_ids(tenant_id, set_aside)
        if records:
            await self._vectors.upsert(records)
        for example in save:
            await self._knowledge.save_sql_example(example)
        removed = 0
        if gretel is not None:
            removed = await self._prune_gretel(tenant_id, keep={r.id for r in records})

        summary = SqlExampleImport(
            added=added,
            updated=updated,
            kept=len(index) - added - updated,
            set_aside=len(set_aside),
            gretel=len(patterns_in),
            gretel_removed=removed,
        )
        log.info("sql_examples.imported", tenant_id=tenant_id, **asdict(summary))
        return summary

    async def _prune_gretel(self, tenant_id: str, *, keep: set[str]) -> int:
        prefix = gretel_vector_prefix(tenant_id)
        stored = await self._vectors.list_ids(tenant_id, KnowledgeKind.SQL_EXAMPLE)
        stale = [i for i in stored if i.startswith(prefix) and i not in keep]
        return await self._vectors.delete_ids(tenant_id, stale) if stale else 0

    async def _embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            found = await self._embedder.embed_documents(batch)
            if len(found) != len(batch):
                raise ValidationFailed("Embedder returned a different number of vectors")
            vectors.extend(found)
        return vectors
