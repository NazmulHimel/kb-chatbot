"""Read-only access to the shop database (SQLite) for Text-to-SQL.

Generated SQL is validated before it gets here (Prompt 8.5), and this adapter still assumes
it may be hostile:

* The file is opened with ``mode=ro`` and ``PRAGMA query_only``: nothing can be written.
* An SQLite authorizer allows only reading and calling functions, so ``ATTACH`` (which could
  create or write another file), ``PRAGMA`` and every write are refused by SQLite itself.
* A progress handler stops the query once ``timeout_s`` has passed, also while rows are
  fetched.
* SQLite limits cap each string or blob value (and the SQL text) at 100 KB: a single step
  such as ``zeroblob(300000000)`` would otherwise allocate hundreds of MB before the
  deadline is ever checked.
* At most ``row_limit`` rows are returned; one more is read to set ``truncated``.

Each call opens its own connection in a worker thread (cheap for SQLite, and connections are
never shared between threads). Database errors become :class:`SQLExecutionFailed`: a generic
message for users, the SQLite text in ``detail`` for logs and the repair prompt.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import structlog

from kbbot.core.errors import ServiceUnavailable, SQLExecutionFailed
from kbbot.domain.models import ColumnSchema, SQLResult, TableSchema
from kbbot.infrastructure.shop.seed import connect_readonly

log = structlog.get_logger(__name__)

_ALLOWED_ACTIONS = frozenset(
    {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
)
_DENIED_FUNCTIONS = frozenset({"load_extension"})
MAX_VALUE_BYTES = 100_000
MAX_SQL_BYTES = 100_000
_LIMITS = {
    sqlite3.SQLITE_LIMIT_LENGTH: MAX_VALUE_BYTES,
    sqlite3.SQLITE_LIMIT_SQL_LENGTH: MAX_SQL_BYTES,
    sqlite3.SQLITE_LIMIT_ATTACHED: 0,
}
_MISSING = (
    "The shop database is missing. Run: .\\.venv\\Scripts\\python.exe scripts\\seed_shop_db.py"
)
_NOT_A_COLUMN = frozenset({"CONSTRAINT", "PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "CREATE", ")"})
_LEADING_NOTE = re.compile(r"^(\w+)\s*:\s*(.+)$")


def _authorize(action: int, arg1: str | None, arg2: str | None, *_: str | None) -> int:
    if action not in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in _DENIED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _cell(value: Any) -> Any:
    """Values that serialise to JSON: blobs are summarised (the shop has none today)."""
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    return value


def column_notes(ddl: str) -> dict[str, str]:
    """Comments from a ``CREATE TABLE`` statement, by column.

    ``price REAL NOT NULL, -- BDT`` gives ``{"price": "BDT"}``; a comment-only line
    ``-- status: pending|paid`` describes the column it names.
    """
    notes: dict[str, str] = {}
    for line in ddl.splitlines():
        code, marker, comment = line.partition("--")
        comment = comment.strip()
        if not marker or not comment:
            continue
        if code.strip():
            name = code.split()[0].strip('"`[]')
            if name.upper() not in _NOT_A_COLUMN:
                notes[name] = comment
        elif match := _LEADING_NOTE.match(comment):
            notes[match.group(1)] = match.group(2).strip()
    return notes


class SqliteShopDatabase:
    """``ShopDatabasePort`` over a SQLite file."""

    def __init__(self, path: Path, *, row_limit: int = 200, progress_steps: int = 1000) -> None:
        if row_limit <= 0 or progress_steps <= 0:
            raise ValueError("row_limit and progress_steps must be > 0")
        self._path = path
        self._row_limit = row_limit
        self._steps = progress_steps

    async def get_schema(self) -> list[TableSchema]:
        return await asyncio.to_thread(self._read_schema)

    async def execute_readonly(
        self, sql: str, *, params: Mapping[str, Any] | None = None, timeout_s: float = 5.0
    ) -> SQLResult:
        if timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")
        started = time.perf_counter()
        try:
            result = await asyncio.to_thread(self._run, sql, dict(params or {}), timeout_s)
        except SQLExecutionFailed as exc:
            log.warning(
                "shop.query_failed", error=exc.detail, timed_out=exc.timed_out, sql=sql[:1000]
            )
            raise
        log.info(
            "shop.query",
            rows=result.row_count,
            truncated=result.truncated,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        return result

    # ------------------------------------------------------------------ worker thread

    def _connect(self) -> sqlite3.Connection:
        try:
            return connect_readonly(self._path)
        except (FileNotFoundError, sqlite3.OperationalError):
            raise ServiceUnavailable(_MISSING) from None

    def _run(self, sql: str, params: dict[str, Any], timeout_s: float) -> SQLResult:
        connection = self._connect()
        deadline = time.monotonic() + timeout_s
        timed_out = False

        def past_deadline() -> int:
            nonlocal timed_out
            timed_out = time.monotonic() > deadline
            return 1 if timed_out else 0  # non-zero interrupts the statement

        try:
            for limit, value in _LIMITS.items():
                connection.setlimit(limit, value)
            connection.set_authorizer(_authorize)
            connection.set_progress_handler(past_deadline, self._steps)
            try:
                cursor = connection.execute(sql, params)
                if cursor.description is None:
                    raise SQLExecutionFailed(detail="The statement returns no rows (not a query)")
                columns = tuple(str(d[0]) for d in cursor.description)
                rows = cursor.fetchmany(self._row_limit + 1)
            except (sqlite3.Error, sqlite3.Warning) as exc:
                if timed_out:
                    raise SQLExecutionFailed(
                        "The data query took too long.",
                        detail=f"The query ran longer than {timeout_s:g} s and was stopped",
                        timed_out=True,
                    ) from None
                raise SQLExecutionFailed(detail=str(exc)) from None
        finally:
            connection.close()
        return SQLResult(
            columns=columns,
            rows=tuple(tuple(_cell(v) for v in row) for row in rows[: self._row_limit]),
            truncated=len(rows) > self._row_limit,
        )

    def _read_schema(self) -> list[TableSchema]:
        connection = self._connect()
        try:
            tables = connection.execute(
                "SELECT name, sql FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            schema = []
            for name, ddl in tables:
                notes = column_notes(ddl or "")
                references = {
                    source: f"{target_table}.{target_column or 'id'}"
                    for _, _, target_table, source, target_column, *_ in connection.execute(
                        "SELECT * FROM pragma_foreign_key_list(?)", (name,)
                    )
                }
                columns = tuple(
                    ColumnSchema(
                        name=column,
                        type=declared or "",
                        nullable=not (not_null or pk),
                        primary_key=pk > 0,
                        description=notes.get(column),
                        references=references.get(column),
                    )
                    for _, column, declared, not_null, _, pk in connection.execute(
                        "SELECT * FROM pragma_table_info(?)", (name,)
                    )
                )
                schema.append(TableSchema(name=name, columns=columns))
            return schema
        finally:
            connection.close()
