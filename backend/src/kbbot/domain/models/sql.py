"""Text-to-SQL value objects and shop schema description."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from kbbot.domain.models.common import require


@dataclass(frozen=True, slots=True, kw_only=True)
class SQLQuery:
    """A generated SQL statement and whether it passed the safety validator."""

    sql: str
    tables: tuple[str, ...] = ()
    validated: bool = False
    reasoning: str | None = None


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


@dataclass(frozen=True, slots=True, kw_only=True)
class TableSchema:
    """A shop table and its columns."""

    name: str
    columns: tuple[ColumnSchema, ...]
    description: str | None = None
