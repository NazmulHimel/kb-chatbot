"""The SQL validator: what it refuses, and how it rewrites what it accepts."""

import re
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from kbbot.application.sql.validator import MAX_SQL_CHARS, SQLValidator
from kbbot.core.errors import UnsafeSQL
from kbbot.domain.models import SQLQuery

# The columns each table shows to a query; customers.email is left out, as the catalog does.
TABLES = {
    "categories": ("id", "tenant_id", "name"),
    "products": ("id", "tenant_id", "category_id", "name", "price"),
    "customers": ("id", "tenant_id", "city"),
    "orders": ("id", "tenant_id", "customer_id", "status", "total"),
    "order_items": ("id", "tenant_id", "order_id", "product_id", "quantity"),
    "payments": ("id", "tenant_id", "order_id", "method"),
}
NOW = datetime(2026, 11, 30, 20, 30, tzinfo=UTC)  # already 1 December in Dhaka (UTC+6)


@pytest.fixture
def validator() -> SQLValidator:
    return SQLValidator(row_limit=200, timezone=ZoneInfo("Asia/Dhaka"))


def check(validator: SQLValidator, sql: str) -> SQLQuery:
    return validator.validate(sql, tenant_id="demo", tables=TABLES, now=NOW)


def scoped(table: str, alias: str | None = None) -> str:
    columns = ", ".join(f'"{c}"' for c in TABLES[table])
    return f"(SELECT {columns} FROM {table} WHERE tenant_id = :tenant_id) AS {alias or table}"  # noqa: S608


# --------------------------------------------------------------------------- refused


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("DELETE FROM orders", "Only SELECT"),
        ("UPDATE orders SET status = 'x'", "Only SELECT"),
        ("INSERT INTO orders (id) VALUES (1)", "Only SELECT"),
        ("REPLACE INTO orders (id) VALUES (1)", "Only SELECT"),
        ("DROP TABLE orders", "Only SELECT"),
        ("CREATE TABLE x (a INT)", "Only SELECT"),
        ("ALTER TABLE orders ADD COLUMN x INT", "Only SELECT"),
        ("PRAGMA table_info(orders)", "Only SELECT"),
        ("ATTACH DATABASE 'other.db' AS other", "Only SELECT"),
        ("DETACH DATABASE other", "Only SELECT"),
        ("VACUUM INTO 'copy.db'", "Only SELECT"),
        ("BEGIN TRANSACTION", "Only SELECT"),
        ("WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x", "found DELETE"),
        ("SELECT 1; SELECT 2", "Exactly one statement"),
        ("SELECT * FROM orders; DELETE FROM orders", "Exactly one statement"),
        ("   ", "empty"),
        (";", "Exactly one statement"),
        ("SELECT * FROM (", "could not be parsed"),
        ("SELECT * FROM coupons", "Unknown table(s): coupons"),
        ("SELECT * FROM orders JOIN sqlite_master", "Unknown table(s): sqlite_master"),
        ("SELECT * FROM sqlite_schema", "Unknown table(s)"),
        ("SELECT * FROM main.orders", "plain table names"),
        ("SELECT * FROM temp.orders", "plain table names"),
        ("SELECT * FROM pragma_table_info('orders')", "Table functions"),
        ("SELECT * FROM json_each('[1]')", "Table functions"),
        ("WITH orders AS (SELECT 1 AS id) SELECT * FROM orders", "must not repeat table names"),
        ("SELECT * FROM orders WHERE tenant_id = :tenant_id", "parameters are not allowed"),
        ("SELECT * FROM orders WHERE id = ?", "parameters are not allowed"),
        ("SELECT * FROM orders WHERE id = @id", "parameters are not allowed"),
        ("SELECT * FROM orders WHERE id = $id", "parameters are not allowed"),
        ("SELECT load_extension('evil')", "load_extension() is not allowed"),
        ("SELECT * FROM orders WHERE id = ?1", "could not be parsed"),
        ("SELECT readfile('/etc/passwd')", "readfile() is not allowed"),
    ],
)
def test_unsafe_queries_are_refused(validator: SQLValidator, sql: str, reason: str) -> None:
    with pytest.raises(UnsafeSQL, match=re.escape(reason)):
        check(validator, sql)


def test_overlong_queries_are_refused(validator: SQLValidator) -> None:
    with pytest.raises(UnsafeSQL, match="longer than"):
        check(validator, "SELECT 1" + " " * MAX_SQL_CHARS)


def test_every_unknown_table_is_named(validator: SQLValidator) -> None:
    with pytest.raises(UnsafeSQL, match=r"Unknown table\(s\): coupons, users"):
        check(validator, "SELECT * FROM users JOIN coupons ON 1 JOIN orders ON 1")


# --------------------------------------------------------------------------- tenant scope


def test_every_table_reference_is_scoped_to_the_tenant(validator: SQLValidator) -> None:
    query = check(
        validator,
        "SELECT o.status, c.city FROM orders o "
        "LEFT JOIN customers AS c ON c.id = o.customer_id "
        "WHERE o.id IN (SELECT order_id FROM payments WHERE method = 'bkash')",
    )
    assert scoped("orders", "o") in query.sql
    assert scoped("customers", "c") in query.sql
    assert scoped("payments") in query.sql
    assert query.sql.count(":tenant_id") == 3
    assert query.tables == ("customers", "orders", "payments")
    assert query.validated
    assert dict(query.params) == {"tenant_id": "demo", "now": "2026-12-01 02:30:00"}


def test_ctes_and_set_operations(validator: SQLValidator) -> None:
    query = check(
        validator,
        "WITH big AS (SELECT customer_id FROM orders WHERE total > 5000) "
        "SELECT customer_id FROM big UNION SELECT id FROM customers",
    )
    assert scoped("orders") in query.sql
    assert scoped("customers") in query.sql
    assert "FROM big" in query.sql  # a CTE reference is not a table
    assert query.sql.count(":tenant_id") == 2


def test_recursive_ctes_are_allowed(validator: SQLValidator) -> None:
    query = check(
        validator,
        "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 3) "
        "SELECT x, (SELECT COUNT(*) FROM orders) FROM n",
    )
    assert query.sql.count(":tenant_id") == 1


def test_table_names_ignore_case(validator: SQLValidator) -> None:
    query = check(validator, "SELECT Orders.total FROM ORDERS AS Orders")
    assert scoped("orders", "Orders") in query.sql
    assert query.tables == ("orders",)


def test_queries_without_tables_are_allowed(validator: SQLValidator) -> None:
    assert check(validator, "SELECT 1 + 1").tables == ()


def test_a_table_shows_only_the_columns_it_is_given(validator: SQLValidator) -> None:
    query = check(validator, "SELECT * FROM customers")
    assert scoped("customers") in query.sql
    assert "email" not in query.sql
    star = check(validator, "SELECT c.* FROM customers c JOIN orders o ON o.customer_id = c.id")
    assert scoped("customers", "c") in star.sql
    assert "email" not in star.sql


def test_a_named_hidden_column_is_left_for_the_database_to_refuse(
    validator: SQLValidator,
) -> None:
    # The selection has no email column, so SQLite answers "no such column".
    query = check(validator, "SELECT email FROM customers WHERE email LIKE '%@x.com'")
    assert scoped("customers") in query.sql
    assert query.sql.startswith("SELECT email FROM (SELECT")


def test_a_table_without_readable_columns_is_refused(validator: SQLValidator) -> None:
    with pytest.raises(UnsafeSQL, match="secrets has no columns that may be read"):
        validator.validate("SELECT 1 FROM secrets", tenant_id="t", tables={"secrets": ()}, now=NOW)


def test_column_names_are_quoted_in_the_selection(validator: SQLValidator) -> None:
    tables = {"orders": ("id", "tenant_id", 'odd"name')}
    query = validator.validate("SELECT * FROM orders", tenant_id="t", tables=tables, now=NOW)
    assert '"odd""name"' in query.sql


# --------------------------------------------------------------------------- shop time


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT date('now')", "DATE(:now)"),
        (
            "SELECT date('NOW', 'start of month', '-1 month')",
            "DATE(:now, 'start of month', '-1 month')",
        ),
        ("SELECT datetime('now', '-7 days')", "DATETIME(:now, '-7 days')"),
        ("SELECT strftime('%Y-%m', 'now')", "STRFTIME('%Y-%m', :now)"),
        ("SELECT julianday('now') - julianday('2026-01-01')", "JULIANDAY(:now) - JULIANDAY("),
        ("SELECT CURRENT_DATE", "DATE(:now)"),
        ("SELECT CURRENT_TIMESTAMP", "SELECT :now"),
        ("SELECT CURRENT_TIME", "TIME(:now)"),
        ("SELECT date('now', 'localtime')", "DATE(:now)"),
        ("SELECT strftime('%H', 'now', 'utc')", "STRFTIME('%H', :now)"),
    ],
)
def test_now_is_the_shops_local_time(validator: SQLValidator, sql: str, expected: str) -> None:
    query = check(validator, sql)
    assert expected in query.sql
    assert "'now'" not in query.sql.lower()
    assert "current_" not in query.sql.lower()
    assert "localtime" not in query.sql.lower()


def test_only_date_function_arguments_are_rewritten(validator: SQLValidator) -> None:
    sql = "SELECT 'now' AS word, upper('utc'), status FROM orders WHERE status <> 'now'"
    query = check(validator, sql)
    assert "'now' AS word" in query.sql
    assert "UPPER('utc')" in query.sql
    assert "<> 'now'" in query.sql


def test_now_is_converted_to_the_configured_zone() -> None:
    validator = SQLValidator(row_limit=10, timezone=timezone(timedelta(hours=-5)))
    query = validator.validate("SELECT 1", tenant_id="t", tables={}, now=NOW)
    assert query.params["now"] == "2026-11-30 15:30:00"
    with pytest.raises(ValueError, match="timezone-aware"):
        validator.validate("SELECT 1", tenant_id="t", tables={}, now=datetime(2026, 1, 1))


# --------------------------------------------------------------------------- row cap


@pytest.mark.parametrize(
    ("limit", "expected"),
    [
        ("", "LIMIT 201"),
        ("LIMIT 5", "LIMIT 5"),
        ("LIMIT 200", "LIMIT 200"),
        ("LIMIT 201", "LIMIT 201"),
        ("LIMIT 5000", "LIMIT 201"),
        ("LIMIT -1", "LIMIT 201"),
        ("LIMIT 0", "LIMIT 201"),
        ("LIMIT 2.5", "LIMIT 201"),
        ("LIMIT (SELECT 2)", "LIMIT 201"),
        ("LIMIT 10 OFFSET 20", "LIMIT 10 OFFSET 20"),
        ("LIMIT 20, 5000", "LIMIT 201 OFFSET 20"),
    ],
)
def test_the_outer_limit_is_capped(validator: SQLValidator, limit: str, expected: str) -> None:
    query = check(validator, f"SELECT id FROM orders ORDER BY id {limit}")  # noqa: S608
    assert query.sql.endswith(expected)


def test_set_operations_are_capped_as_a_whole(validator: SQLValidator) -> None:
    query = check(validator, "SELECT id FROM orders UNION ALL SELECT id FROM payments")
    assert query.sql.endswith("LIMIT 201")
    assert query.sql.count("LIMIT") == 1


def test_inner_limits_are_left_alone(validator: SQLValidator) -> None:
    query = check(validator, "SELECT * FROM (SELECT id FROM orders LIMIT 9999) AS x LIMIT 3")
    assert "LIMIT 9999" in query.sql
    assert query.sql.endswith("LIMIT 3")


def test_row_limit_must_be_positive() -> None:
    with pytest.raises(ValueError, match="row_limit"):
        SQLValidator(row_limit=0, timezone=UTC)


def test_quoted_identifiers_that_look_like_parameters_are_columns(validator: SQLValidator) -> None:
    assert '"$id"' in check(validator, 'SELECT "$id" FROM orders').sql
