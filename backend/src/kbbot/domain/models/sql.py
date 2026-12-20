"""Text-to-SQL value objects and shop schema description."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from kbbot.domain.ids import new_id
from kbbot.domain.models.common import Metadata, freeze, require, utcnow


@dataclass(frozen=True, slots=True, kw_only=True)
class SQLQuery:
    """A generated SQL statement and whether it passed the safety validator.

    After validation ``sql`` is the statement to execute and ``params`` its bound values
    (the tenant and the shop's current time).
    """

    sql: str
    tables: tuple[str, ...] = ()
    validated: bool = False
    reasoning: str | None = None
    params: Metadata = field(default_factory=freeze)


@dataclass(frozen=True, slots=True, kw_only=True)
class SQLResult:
    """Rows returned by a read-only query."""

    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool = False

    def __post_init__(self) -> None:
        width = len(self.columns)
        require(all(len(row) == width for row in self.rows), "Every row must match the columns")

    @property
    def row_count(self) -> int:
        """Number of rows returned."""
        return len(self.rows)


@dataclass(frozen=True, slots=True, kw_only=True)
class ColumnSchema:
    """A column of a shop table, with an optional human description."""

    name: str
    type: str
    nullable: bool = True
    primary_key: bool = False
    description: str | None = None
    references: str | None = None  # "table.column" for a foreign key


@dataclass(frozen=True, slots=True, kw_only=True)
class TableSchema:
    """A shop table and its columns."""

    name: str
    columns: tuple[ColumnSchema, ...]
    description: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SchemaAnnotation:
    """An admin's description of a shop table (``column_name`` None) or of one column."""

    tenant_id: str
    table_name: str
    description: str
    column_name: str | None = None
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        require(bool(self.table_name.strip()), "SchemaAnnotation needs a table name")
        require(bool(self.description.strip()), "SchemaAnnotation needs a description")
        require(self.column_name is None or bool(self.column_name.strip()), "Empty column name")
