"""The schema catalog: what the Text-to-SQL model is told about the shop tables.

A **table card** describes one table in plain text: its description, its columns with types,
notes, join targets and a few sample values. Cards are embedded (``kind=schema``, vector id
``schema:<tenant>:<table>``) so the tables relevant to a question can be found by search, and
the same text goes into the SQL prompt.

* An admin annotation wins over the comment in the table's DDL.
* ``tenant_id`` is left out: the SQL validator adds the tenant filter itself (Prompt 8.5).
  Tables without a ``tenant_id`` column cannot be scoped to a tenant and are not offered.
* Samples are the most common values **of the tenant**, never of another tenant. Key columns
  get none (ids say nothing), and neither do personal data columns (e-mail, phone, address,
  people's names, parcel tracking numbers, secrets): cards are sent to an external LLM.
* Indexing and saving annotations hold one lock per tenant, so a slow full re-index cannot
  overwrite a card that an admin saved while it was embedding.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Any

import structlog

from kbbot.core.concurrency import KeyedLock
from kbbot.core.errors import Conflict, NotFound, SQLExecutionFailed, ValidationFailed
from kbbot.domain.models import (
    ColumnSchema,
    IngestionJob,
    JobCounts,
    KnowledgeKind,
    SchemaAnnotation,
    TableSchema,
    VectorRecord,
    freeze,
)
from kbbot.domain.ports import (
    EmbedderPort,
    SchemaAnnotationRepository,
    ShopDatabasePort,
    VectorStorePort,
)

log = structlog.get_logger(__name__)

INDEX_SCHEMA = "index_schema"
TENANT_COLUMN = "tenant_id"
SAMPLE_COUNT = 3
SAMPLE_CHARS = 60
MAX_DESCRIPTION_CHARS = 1000

_SENSITIVE = re.compile(
    r"(^|_)(e?mail|phone|mobile|address|password|passwd|secret|token|nid|ssn|card_number|"
    r"dob|birth|tracking)",
    re.IGNORECASE,
)
_PEOPLE_TABLES = frozenset({"customers", "users", "employees", "staff", "members", "people"})
_PERSON_NAMES = frozenset({"name", "first_name", "last_name", "full_name"})


def is_sensitive(table: str, column: str) -> bool:
    """Personal data or secrets: never sampled into a card."""
    if _SENSITIVE.search(column):
        return True
    return table.lower() in _PEOPLE_TABLES and column.lower() in _PERSON_NAMES


def readable_columns(schema: Mapping[str, TableSchema]) -> dict[str, tuple[str, ...]]:
    """The columns model-written SQL may see, per table: all but the personal ones."""
    return {
        name: tuple(c.name for c in table.columns if not is_sensitive(name, c.name))
        for name, table in schema.items()
    }


def schema_vector_id(tenant_id: str, table: str) -> str:
    return f"schema:{tenant_id}:{table}"


def descriptions_version(descriptions: Mapping[str | None, str | None]) -> str:
    """Tells one set of admin descriptions (by column, None is the table) from another."""
    given = sorted((column or "", text) for column, text in descriptions.items() if text)
    return hashlib.sha256(json.dumps(given).encode()).hexdigest()[:16]


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _show(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = " ".join(str(value).split())
    return text if len(text) <= SAMPLE_CHARS else text[: SAMPLE_CHARS - 1] + "…"


@dataclass(frozen=True, slots=True, kw_only=True)
class ColumnCard:
    name: str
    type: str
    primary_key: bool = False
    note: str | None = None  # from the DDL comment
    annotation: str | None = None  # from an admin
    references: str | None = None
    samples: tuple[str, ...] = ()
    sensitive: bool = False

    @property
    def description(self) -> str | None:
        return self.annotation or self.note

    @property
    def line(self) -> str:
        kind = f"{self.type or 'ANY'}, primary key" if self.primary_key else self.type or "ANY"
        text = f"- {self.name} ({kind})"
        if self.references:
            text += f" -> {self.references}"
        if self.description:
            text += f": {self.description}"
        if self.samples:
            text += f". Examples: {', '.join(self.samples)}"
        return text


@dataclass(frozen=True, slots=True, kw_only=True)
class TableCard:
    name: str
    columns: tuple[ColumnCard, ...]
    note: str | None = None
    annotation: str | None = None

    @property
    def description(self) -> str | None:
        return self.annotation or self.note

    @property
    def text(self) -> str:
        """The card as embedded and as shown to the SQL model."""
        lines = [f"Table: {self.name}"]
        if self.description:
            lines.append(f"Description: {self.description}")
        lines.append("Columns:")
        lines.extend(c.line for c in self.columns)
        return "\n".join(lines)

    @property
    def version(self) -> str:
        """Changes with the admin descriptions, and with nothing else."""
        return descriptions_version(
            {None: self.annotation, **{c.name: c.annotation for c in self.columns}}
        )

    def column(self, name: str) -> ColumnCard | None:
        return next((c for c in self.columns if c.name == name), None)


class SchemaCatalog:
    """Builds table cards from the shop schema, annotations and the tenant's data."""

    def __init__(
        self,
        *,
        shop: ShopDatabasePort,
        annotations: SchemaAnnotationRepository,
        sample_timeout_s: float = 2.0,
    ) -> None:
        self._shop = shop
        self._annotations = annotations
        self._sample_timeout_s = sample_timeout_s

    async def tables(self) -> dict[str, TableSchema]:
        """Tables that can be scoped to a tenant, by name."""
        return {
            t.name: t
            for t in await self._shop.get_schema()
            if any(c.name == TENANT_COLUMN for c in t.columns)
        }

    async def check_tables(self, names: Sequence[str]) -> None:
        """Refuse names that are not catalogued tables (typos would index nothing)."""
        if unknown := sorted(set(names) - set(await self.tables())):
            raise ValidationFailed(f"Unknown table(s): {', '.join(unknown)}")

    async def cards(
        self, tenant_id: str, *, tables: Sequence[str] | None = None
    ) -> list[TableCard]:
        """Cards for every queryable table (or the named ones that exist), by name."""
        schema = await self.tables()
        wanted = sorted(schema) if tables is None else sorted(set(tables) & set(schema))
        stored = await self._annotations.list_annotations(tenant_id)
        return [
            await self._card(tenant_id, schema[name], [a for a in stored if a.table_name == name])
            for name in wanted
        ]

    async def card(
        self,
        tenant_id: str,
        table: str,
        *,
        annotations: Sequence[SchemaAnnotation] | None = None,
    ) -> TableCard:
        """One table's card; ``annotations`` replaces the stored ones (to preview an edit)."""
        schema = (await self.tables()).get(table)
        if schema is None:
            raise NotFound(f"Table {table!r} not found")
        if annotations is None:
            annotations = await self._annotations.list_annotations(tenant_id, table_name=table)
        return await self._card(tenant_id, schema, annotations)

    async def _card(
        self, tenant_id: str, schema: TableSchema, annotations: Sequence[SchemaAnnotation]
    ) -> TableCard:
        notes = {a.column_name: a.description for a in annotations}
        visible = [c for c in schema.columns if c.name != TENANT_COLUMN]
        samples = await asyncio.gather(*(self._samples(tenant_id, schema.name, c) for c in visible))
        return TableCard(
            name=schema.name,
            note=schema.description,
            annotation=notes.get(None),
            columns=tuple(
                ColumnCard(
                    name=c.name,
                    type=c.type,
                    primary_key=c.primary_key,
                    note=c.description,
                    annotation=notes.get(c.name),
                    references=c.references,
                    samples=found,
                    sensitive=is_sensitive(schema.name, c.name),
                )
                for c, found in zip(visible, samples, strict=True)
            ),
        )

    async def _samples(self, tenant_id: str, table: str, column: ColumnSchema) -> tuple[str, ...]:
        if column.primary_key or column.references or is_sensitive(table, column.name):
            return ()
        name = _quote(column.name)
        sql = (
            f"SELECT {name} AS value, count(*) AS n FROM {_quote(table)} "  # noqa: S608
            f"WHERE {_quote(TENANT_COLUMN)} = :tenant_id AND {name} IS NOT NULL "
            f"GROUP BY 1 ORDER BY n DESC, value LIMIT {SAMPLE_COUNT}"
        )
        try:
            result = await self._shop.execute_readonly(
                sql, params={"tenant_id": tenant_id}, timeout_s=self._sample_timeout_s
            )
        except SQLExecutionFailed as exc:  # samples are a nice-to-have
            log.warning("schema.samples_failed", table=table, column=column.name, error=exc.detail)
            return ()
        return tuple(_show(row[0]) for row in result.rows)


class IndexSchema:
    """Embed table cards as ``kind=schema`` so SQL generation can find relevant tables."""

    def __init__(
        self,
        *,
        catalog: SchemaCatalog,
        embedder: EmbedderPort,
        vectors: VectorStorePort,
        locks: KeyedLock | None = None,
    ) -> None:
        self._catalog = catalog
        self._embedder = embedder
        self._vectors = vectors
        self._locks = locks if locks is not None else KeyedLock()

    @asynccontextmanager
    async def lock(self, tenant_id: str) -> AsyncIterator[None]:
        """Held from reading a tenant's cards until their vectors are written."""
        async with self._locks(("schema", tenant_id)):
            yield

    async def execute(self, tenant_id: str, *, tables: Sequence[str] | None = None) -> int:
        """Re-index the tenant's cards (all, or the named tables); returns how many.

        A full re-index also removes the cards of tables that left the catalog (dropped from
        the shop database, or no longer tenant-scoped), so search cannot offer them.
        """
        removed = 0
        async with self.lock(tenant_id):
            cards = await self._catalog.cards(tenant_id, tables=tables)
            records = await self.records(tenant_id, cards)
            await self._vectors.upsert(records)
            if tables is None:
                keep = {r.id for r in records}
                stored = await self._vectors.list_ids(tenant_id, KnowledgeKind.SCHEMA)
                if stale := [i for i in stored if i not in keep]:
                    removed = await self._vectors.delete_ids(tenant_id, stale)
        log.info("schema.indexed", tenant_id=tenant_id, tables=len(cards), removed=removed)
        return len(cards)

    async def records(self, tenant_id: str, cards: Sequence[TableCard]) -> list[VectorRecord]:
        if not cards:
            return []
        vectors = await self._embedder.embed_documents([c.text for c in cards])
        if len(vectors) != len(cards):
            raise ValidationFailed("Embedder returned a different number of vectors")
        return [
            VectorRecord(
                id=schema_vector_id(tenant_id, card.name),
                tenant_id=tenant_id,
                kind=KnowledgeKind.SCHEMA,
                text=card.text,
                embedding=tuple(vector),
                metadata=freeze({"table": card.name}),
            )
            for card, vector in zip(cards, vectors, strict=True)
        ]

    async def handle_job(self, job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
        """``index_schema`` job: payload ``{"tables": [...]}`` limits it to some tables."""
        tables = payload.get("tables")
        count = await self.execute(
            job.tenant_id, tables=[str(t) for t in tables] if tables else None
        )
        return replace(job, counts=JobCounts(documents_seen=count, documents_ingested=count))


class AnnotateTable:
    """Replace a table's admin descriptions and re-index its card."""

    def __init__(
        self,
        *,
        catalog: SchemaCatalog,
        annotations: SchemaAnnotationRepository,
        index: IndexSchema,
        vectors: VectorStorePort,
    ) -> None:
        self._catalog = catalog
        self._annotations = annotations
        self._index = index
        self._vectors = vectors

    async def execute(
        self,
        tenant_id: str,
        table: str,
        *,
        description: str | None,
        columns: Mapping[str, str | None],
        seen: str | None = None,
    ) -> TableCard:
        """Blank or missing descriptions fall back to the DDL comment.

        ``seen`` is the :attr:`TableCard.version` the admin has read. :class:`Conflict` if
        somebody has saved other descriptions since, because this call replaces all of them.

        The new card is embedded before anything is saved, so an unavailable embedding
        model leaves the stored annotations unchanged.
        """
        schema = (await self._catalog.tables()).get(table)
        if schema is None:
            raise NotFound(f"Table {table!r} not found")
        known = {c.name for c in schema.columns if c.name != TENANT_COLUMN}
        if unknown := sorted(set(columns) - known):
            raise ValidationFailed(f"Unknown column(s) in {table}: {', '.join(unknown)}")
        texts: dict[str | None, str | None] = {None: description}
        texts.update(columns)
        if any(t is not None and len(t.strip()) > MAX_DESCRIPTION_CHARS for t in texts.values()):
            limit = MAX_DESCRIPTION_CHARS
            raise ValidationFailed(f"Descriptions are limited to {limit} characters")
        annotations = [
            SchemaAnnotation(
                tenant_id=tenant_id, table_name=table, column_name=column, description=text.strip()
            )
            for column, text in texts.items()
            if text is not None and text.strip()
        ]
        async with self._index.lock(tenant_id):
            if seen is not None:
                stored = await self._annotations.list_annotations(tenant_id, table_name=table)
                now = {a.column_name: a.description for a in stored}
                # As on the card: without columns that the table no longer has.
                if seen != descriptions_version({k: now.get(k) for k in (None, *known)}):
                    raise Conflict("The descriptions have changed since you read them.")
            card = await self._catalog.card(tenant_id, table, annotations=annotations)
            records = await self._index.records(tenant_id, [card])
            await self._annotations.replace_table_annotations(tenant_id, table, annotations)
            await self._vectors.upsert(records)
        log.info("schema.annotated", table=table, annotations=len(annotations))
        return card
