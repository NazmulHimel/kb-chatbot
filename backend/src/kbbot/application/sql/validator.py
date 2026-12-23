"""Check model-written SQL and rewrite it so it can only read one tenant's rows.

The LLM writes SQL for the shop schema without ``tenant_id`` (cards hide it). This module is
the safety boundary between that text and the database:

1. **One read-only query.** Exactly one statement, a ``SELECT`` or set operation (``WITH``
   allowed). Writes, DDL, ``PRAGMA``, ``ATTACH``, transactions, unparsed commands and
   dangerous functions (``load_extension``, ``readfile``...) are refused anywhere in the tree.
2. **Known tables only.** Every table must be in the schema catalog, unqualified (no
   ``main.orders``, no ``sqlite_master``), and not a table function (``pragma_table_info``).
   CTE names may not shadow a table, so a name is either a CTE or a real table.
3. **Tenant isolation and no personal columns.** Every real table reference becomes
   ``(SELECT "id", "status", ... FROM orders WHERE tenant_id = :tenant_id) AS orders``
   (keeping the alias). This is correct for joins, outer joins, subqueries, CTEs and set
   operations, because the filter sits on the table itself, not on the query around it. The
   tenant is a bound parameter, never text in the SQL, and parameters in the model's SQL are
   refused. The selection holds only the columns the caller allows (the schema catalog leaves
   out e-mail, phone, address and the like), so for the query those columns do not exist,
   whatever it writes: ``SELECT email`` fails with "no such column", and ``SELECT *`` lists
   only the others.
4. **Shop time.** SQLite's ``'now'`` and ``CURRENT_DATE``/``CURRENT_TIMESTAMP``/``CURRENT_TIME``
   are UTC, but the shop's timestamps are local. They become the bound ``:now`` (the shop's
   local time), and ``'localtime'``/``'utc'`` modifiers are dropped because ``:now`` is
   already local.
5. **Row cap.** The outer ``LIMIT`` is kept when it is at most ``row_limit``. A missing,
   unbounded (``LIMIT -1``), computed or larger limit becomes ``row_limit + 1``: the extra row
   lets the shop adapter (which returns ``row_limit`` rows) report that the result was cut.

The shop adapter adds its own walls (read-only connection, authorizer, time limit), so a gap
here is not a breach on its own, but this layer is what keeps tenants apart.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import datetime, tzinfo
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from kbbot.core.errors import UnsafeSQL
from kbbot.domain.models import SQLQuery, freeze

DIALECT = "sqlite"
TENANT_COLUMN = "tenant_id"
TENANT_PARAM = "tenant_id"
NOW_PARAM = "now"
MAX_SQL_CHARS = 20_000

_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = tuple(
    node
    for name in (
        "Insert",
        "Update",
        "Delete",
        "Merge",
        "Create",
        "Drop",
        "Alter",
        "TruncateTable",
        "Command",
        "Pragma",
        "Attach",
        "Detach",
        "Transaction",
        "Commit",
        "Rollback",
        "Set",
        "Use",
        "Copy",
        "LoadData",
        "Into",
        "Analyze",
    )
    if isinstance(node := getattr(exp, name, None), type)
)
_FORBIDDEN_FUNCTIONS = frozenset(
    {
        "load_extension",
        "readfile",
        "writefile",
        "edit",
        "fts3_tokenizer",
        "sqlite_compileoption_get",
    }
)
_Root = exp.Select | exp.SetOperation  # what a validated query's tree is
_ZONE_MODIFIERS = frozenset({"localtime", "utc"})
_DATE_FUNCTIONS = frozenset(
    {"date", "time", "datetime", "julianday", "unixepoch", "strftime", "timediff"}
)


def _describe(node: exp.Expr) -> str:
    return type(node).__name__.upper()


class SQLValidator:
    """Validates one model-written query and rewrites it for a tenant (see module docs)."""

    def __init__(self, *, row_limit: int, timezone: tzinfo) -> None:
        if row_limit <= 0:
            raise ValueError("row_limit must be > 0")
        self._row_limit = row_limit
        self._timezone = timezone

    @property
    def row_limit(self) -> int:
        return self._row_limit

    @property
    def timezone(self) -> tzinfo:
        """The shop's zone: ``now`` is bound in it, so "today" means the shop's today."""
        return self._timezone

    def validate(
        self, sql: str, *, tenant_id: str, tables: Mapping[str, Collection[str]], now: datetime
    ) -> SQLQuery:
        """The rewritten, validated query with its parameters; :class:`UnsafeSQL` if refused.

        ``tables`` maps the catalogued tables the query may read to the columns it may see;
        ``now`` must be aware.
        """
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        root = self._parse(sql)
        catalog = {t.lower(): t for t in tables}
        self._check_tree(root)
        used = self._scope_tables(root, catalog, tables)
        root = self._bind_now(root)
        self._cap_rows(root)
        local_now = now.astimezone(self._timezone).strftime("%Y-%m-%d %H:%M:%S")
        return SQLQuery(
            sql=root.sql(dialect=DIALECT),
            tables=tuple(sorted(used)),
            validated=True,
            params=freeze({TENANT_PARAM: tenant_id, NOW_PARAM: local_now}),
        )

    # ------------------------------------------------------------------ steps

    @staticmethod
    def _parse(sql: str) -> _Root:
        if not sql.strip():
            raise UnsafeSQL("The query is empty")
        if len(sql) > MAX_SQL_CHARS:
            raise UnsafeSQL(f"The query is longer than {MAX_SQL_CHARS} characters")
        try:
            statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
        except SqlglotError as exc:
            raise UnsafeSQL(f"The query could not be parsed: {str(exc)[:200]}") from exc
        if len(statements) != 1:
            raise UnsafeSQL(f"Exactly one statement is allowed (found {len(statements)})")
        (root,) = statements
        if not isinstance(root, exp.Select | exp.SetOperation):
            raise UnsafeSQL(f"Only SELECT queries are allowed (found {_describe(root)})")
        return root

    @staticmethod
    def _check_tree(root: exp.Expr) -> None:
        for node in root.walk():
            if isinstance(node, _FORBIDDEN_NODES):
                raise UnsafeSQL(f"Only SELECT queries are allowed (found {_describe(node)})")
            if isinstance(node, exp.Placeholder | exp.Parameter) or _looks_like_parameter(node):
                raise UnsafeSQL("Query parameters are not allowed; write literal values")
            if isinstance(node, exp.Func) and _function_name(node) in _FORBIDDEN_FUNCTIONS:
                raise UnsafeSQL(f"The function {_function_name(node)}() is not allowed")

    @staticmethod
    def _scope_tables(
        root: exp.Expr, catalog: dict[str, str], columns: Mapping[str, Collection[str]]
    ) -> set[str]:
        ctes = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE)}
        if shadowing := sorted(ctes & set(catalog)):
            raise UnsafeSQL(f"CTE names must not repeat table names: {', '.join(shadowing)}")
        used: set[str] = set()
        unknown: set[str] = set()
        for table in list(root.find_all(exp.Table)):
            if not isinstance(table.this, exp.Identifier):
                raise UnsafeSQL("Table functions are not allowed in FROM")
            if table.args.get("db") or table.args.get("catalog"):
                raise UnsafeSQL(f"Use plain table names (found {table.sql(dialect=DIALECT)})")
            name = table.name.lower()
            if name in ctes:
                continue
            if name not in catalog:
                unknown.add(table.name)
                continue
            real = catalog[name]
            used.add(real)
            table.replace(_tenant_scoped(real, columns[real], alias=table.alias or table.name))
        if unknown:
            raise UnsafeSQL(f"Unknown table(s): {', '.join(sorted(unknown))}")
        return used

    @staticmethod
    def _bind_now(root: _Root) -> _Root:
        def rewrite(node: exp.Expr) -> exp.Expr | None:
            if isinstance(node, exp.AtTimeZone) and isinstance(node.this, exp.CurrentTimestamp):
                return _now()  # date('now') parses as DATE(CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
            if isinstance(node, exp.CurrentTimestamp):
                return _now()
            if isinstance(node, exp.CurrentDate):
                return exp.Anonymous(this="DATE", expressions=[_now()])
            if isinstance(node, exp.CurrentTime):
                return exp.Anonymous(this="TIME", expressions=[_now()])
            parent = node.parent
            if (
                isinstance(node, exp.Literal)
                and node.is_string
                and isinstance(parent, exp.Anonymous)
                and _function_name(parent) in _DATE_FUNCTIONS
            ):
                value = str(node.this).strip().lower()
                if value == "now":
                    return _now()
                if value in _ZONE_MODIFIERS:
                    return None  # :now is already the shop's local time
            return node

        result = root.transform(rewrite, copy=False)
        assert isinstance(result, exp.Select | exp.SetOperation)
        return result

    def _cap_rows(self, root: _Root) -> None:
        cap = self._row_limit
        limit = root.args.get("limit")
        value = limit.expression if isinstance(limit, exp.Limit) else None
        if isinstance(value, exp.Literal) and not value.is_string:
            try:
                wanted = int(str(value.this))
            except ValueError:
                wanted = 0
            if 0 < wanted <= cap:
                return
        root.set("limit", exp.Limit(expression=exp.Literal.number(cap + 1)))


def _function_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this).lower()
    return node.sql_name().lower()


def _looks_like_parameter(node: exp.Expr) -> bool:
    """sqlglot reads ``$name`` as a column, but SQLite binds it as a parameter."""
    return (
        isinstance(node, exp.Identifier)
        and not node.quoted
        and str(node.this)[:1] in {"$", "@", ":", "?"}
    )


def _now() -> exp.Placeholder:
    return exp.Placeholder(this=NOW_PARAM)


def _tenant_scoped(table: str, columns: Collection[str], *, alias: str) -> exp.Subquery:
    if not columns:
        raise UnsafeSQL(f"The table {table} has no columns that may be read")
    inner: Any = (
        exp.select(*(exp.column(exp.to_identifier(c, quoted=True)) for c in columns))
        .from_(exp.to_table(table))
        .where(exp.column(TENANT_COLUMN).eq(exp.Placeholder(this=TENANT_PARAM)))
    )
    return exp.Subquery(this=inner, alias=exp.TableAlias(this=exp.to_identifier(alias)))
