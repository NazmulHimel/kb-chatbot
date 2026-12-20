"""The read-only shop adapter over a seeded temp database."""

import asyncio
import time
from datetime import date
from pathlib import Path

import pytest

from kbbot.core.config import Settings
from kbbot.core.container import build_container
from kbbot.core.error_handlers import status_for
from kbbot.core.errors import ServiceUnavailable, SQLExecutionFailed
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from kbbot.infrastructure.shop.sqlite_shop_db import (
    MAX_SQL_BYTES,
    MAX_VALUE_BYTES,
    SqliteShopDatabase,
    column_notes,
)

TENANTS = {"demo": Volumes(customers=40, products=30, orders=200), "acme": Volumes(5, 5, 12)}
DEMO = {"tenant_id": "demo"}


@pytest.fixture(scope="module")
def shop_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("shop") / "shop.db"
    seed_shop_database(path, tenants=TENANTS, today=date(2026, 12, 20))
    return path


@pytest.fixture
def shop(shop_path: Path) -> SqliteShopDatabase:
    return SqliteShopDatabase(shop_path, row_limit=50)


async def failure(shop: SqliteShopDatabase, sql: str, **kwargs: object) -> SQLExecutionFailed:
    with pytest.raises(SQLExecutionFailed) as caught:
        await shop.execute_readonly(sql, **kwargs)  # type: ignore[arg-type]
    return caught.value


# --------------------------------------------------------------------------- schema


async def test_schema_lists_tables_columns_and_ddl_comments(shop: SqliteShopDatabase) -> None:
    tables = {t.name: t for t in await shop.get_schema()}
    assert set(tables) == {
        "categories",
        "customers",
        "order_items",
        "orders",
        "payments",
        "products",
        "returns",
        "shipments",
    }
    products = {c.name: c for c in tables["products"].columns}
    assert products["id"].primary_key
    assert not products["id"].nullable
    assert products["price"].type == "REAL"
    assert products["price"].description == "current selling price, BDT"
    assert not products["tenant_id"].nullable
    orders = {c.name: c for c in tables["orders"].columns}
    assert orders["status"].description == (
        "pending|processing|shipped|delivered|cancelled|returned"
    )  # from the comment line above the column
    assert orders["cancelled_at"].nullable
    assert orders["order_number"].description == "shown to customers, e.g. ORD-100042"
    assert orders["customer_id"].description is None


def test_column_notes() -> None:
    ddl = """CREATE TABLE t (
        id    INTEGER PRIMARY KEY,
        price REAL NOT NULL,  -- BDT
        -- state: open|closed
        state TEXT,
        "quoted" TEXT, -- with quotes
        PRIMARY KEY (id) -- not a column
        -- not a column note either
    );"""
    assert column_notes(ddl) == {"price": "BDT", "state": "open|closed", "quoted": "with quotes"}


# --------------------------------------------------------------------------- queries


async def test_queries_return_columns_rows_and_bind_params(shop: SqliteShopDatabase) -> None:
    result = await shop.execute_readonly(
        "SELECT order_number, status FROM orders WHERE tenant_id = :tenant_id "
        "ORDER BY order_number LIMIT 3",
        params=DEMO,
    )
    assert result.columns == ("order_number", "status")
    assert [row[0] for row in result.rows] == ["ORD-100001", "ORD-100002", "ORD-100003"]
    assert not result.truncated
    acme = await shop.execute_readonly(
        "SELECT count(*) FROM orders WHERE tenant_id = :tenant_id", params={"tenant_id": "acme"}
    )
    assert acme.rows == ((12,),)


async def test_analytics_sql_is_allowed(shop: SqliteShopDatabase) -> None:
    """The authorizer must not get in the way of joins, CTEs, windows and date functions."""
    sql = """
        WITH monthly AS (
            SELECT strftime('%Y-%m', o.order_date) AS month, c.name AS category,
                   sum(i.line_total) AS revenue
            FROM orders o
            JOIN order_items i ON i.order_id = o.id
            JOIN products p ON p.id = i.product_id
            JOIN categories c ON c.id = p.category_id
            WHERE o.tenant_id = :tenant_id AND o.status IN ('delivered', 'returned')
            GROUP BY month, category
        )
        SELECT month, category, revenue,
               rank() OVER (PARTITION BY month ORDER BY revenue DESC) AS place,
               CASE WHEN revenue > 10000 THEN 'big' ELSE 'small' END AS size
        FROM monthly
        WHERE month >= (SELECT strftime('%Y-%m', date(max(order_date), '-3 months'))
                        FROM orders WHERE tenant_id = :tenant_id)
        ORDER BY month, place
    """
    result = await shop.execute_readonly(sql, params=DEMO)
    assert result.columns == ("month", "category", "revenue", "place", "size")
    assert result.rows
    recursive = await shop.execute_readonly(
        "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 5) "
        "SELECT sum(x) FROM n"
    )
    assert recursive.rows == ((15,),)


async def test_results_are_capped_at_the_row_limit(shop_path: Path) -> None:
    shop = SqliteShopDatabase(shop_path, row_limit=5)
    capped = await shop.execute_readonly("SELECT id FROM orders")
    assert len(capped.rows) == 5
    assert capped.truncated
    exact = await shop.execute_readonly("SELECT id FROM orders LIMIT 5")
    assert len(exact.rows) == 5
    assert not exact.truncated


async def test_blobs_are_summarised(shop: SqliteShopDatabase) -> None:
    assert (await shop.execute_readonly("SELECT x'0102ff'")).rows == (("<3 bytes>",),)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT length(zeroblob(300000000))",
        "SELECT length(printf('%.*c', 99999, 'x') || printf('%.*c', 99999, 'x'))",
        "SELECT length(randomblob(200000))",
        "SELECT group_concat(name || printf('%.*c', 5000, 'x')) FROM customers",
    ],
)
async def test_huge_values_are_refused_before_they_are_allocated(
    shop: SqliteShopDatabase, sql: str
) -> None:
    """One step can allocate hundreds of MB before the deadline is checked: cap value size."""
    error = await failure(shop, sql, timeout_s=0.2)
    assert "too big" in error.detail
    assert not error.timed_out


async def test_values_and_sql_up_to_the_limits_still_work(shop: SqliteShopDatabase) -> None:
    result = await shop.execute_readonly(f"SELECT length(zeroblob({MAX_VALUE_BYTES}))")
    assert result.rows == ((MAX_VALUE_BYTES,),)
    long_sql = "SELECT 1" + " " * (MAX_SQL_BYTES - 20)
    assert (await shop.execute_readonly(long_sql)).rows == ((1,),)
    error = await failure(shop, "SELECT 1" + " " * MAX_SQL_BYTES)
    assert "too large" in error.detail
    # Oversized printf widths give NULL instead of allocating.
    capped = await shop.execute_readonly("SELECT printf('%.*c', 200000000, 'x')")
    assert capped.rows == ((None,),)


async def test_concurrent_queries_use_their_own_connections(shop: SqliteShopDatabase) -> None:
    results = await asyncio.gather(
        *(shop.execute_readonly("SELECT count(*) FROM customers") for _ in range(8))
    )
    assert {r.rows for r in results} == {((45,),)}


# --------------------------------------------------------------------------- safety


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "UPDATE products SET price = 1",
        "INSERT INTO categories VALUES (999, 'demo', 'x', NULL)",
        "DROP TABLE orders",
        "CREATE TABLE stolen (x)",
        "PRAGMA query_only = OFF",
        "PRAGMA table_info(orders)",
        "SELECT load_extension('evil')",
        "BEGIN",
    ],
)
async def test_writes_pragmas_and_extensions_are_refused(
    shop: SqliteShopDatabase, sql: str
) -> None:
    error = await failure(shop, sql)
    assert not error.timed_out
    assert error.detail  # the SQLite reason, for logs and the repair prompt
    assert (await shop.execute_readonly("SELECT count(*) FROM orders")).rows == ((212,),)


async def test_attach_cannot_create_or_read_other_files(
    shop: SqliteShopDatabase, tmp_path: Path
) -> None:
    target = tmp_path / "created.db"
    error = await failure(shop, f"ATTACH DATABASE '{target.as_posix()}' AS other")
    assert "not authorized" in error.detail
    assert not target.exists()


async def test_multiple_statements_are_refused(shop: SqliteShopDatabase) -> None:
    error = await failure(shop, "SELECT 1; DELETE FROM orders")
    assert "one statement" in error.detail
    empty = await failure(shop, "-- only a comment")
    assert "not a query" in empty.detail


async def test_bad_sql_keeps_the_reason_out_of_the_user_message(
    shop: SqliteShopDatabase,
) -> None:
    error = await failure(shop, "SELECT nope FROM orders")
    assert "no such column: nope" in error.detail
    assert error.message == "The data query could not be run."
    assert "nope" not in error.message
    assert status_for(error) == 422
    missing = await failure(shop, "SELECT * FROM orders WHERE tenant_id = :tenant_id")
    assert "tenant_id" in missing.detail  # no value bound


async def test_slow_queries_are_stopped(shop: SqliteShopDatabase) -> None:
    endless = (
        "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT count(*) FROM n"
    )
    started = time.perf_counter()
    error = await failure(shop, endless, timeout_s=0.2)
    assert time.perf_counter() - started < 3
    assert error.timed_out
    assert error.message == "The data query took too long."
    assert "0.2 s" in error.detail
    # The adapter is fine afterwards.
    assert (await shop.execute_readonly("SELECT 1")).rows == ((1,),)


async def test_a_missing_database_is_reported_with_the_fix(tmp_path: Path) -> None:
    shop = SqliteShopDatabase(tmp_path / "missing.db")
    with pytest.raises(ServiceUnavailable, match="seed_shop_db"):
        await shop.execute_readonly("SELECT 1")
    with pytest.raises(ServiceUnavailable):
        await shop.get_schema()
    assert not (tmp_path / "missing.db").exists()  # read-only open never creates it


async def test_invalid_arguments(shop_path: Path) -> None:
    with pytest.raises(ValueError, match="must be > 0"):
        SqliteShopDatabase(shop_path, row_limit=0)
    with pytest.raises(ValueError, match="timeout_s"):
        await SqliteShopDatabase(shop_path).execute_readonly("SELECT 1", timeout_s=0)


async def test_container_wires_the_shop_from_settings(settings: Settings) -> None:
    container = await build_container(settings)
    try:
        assert isinstance(container.shop, SqliteShopDatabase)
        assert container.shop._path == settings.db.shop_db_path
        assert container.shop._row_limit == settings.sql.row_limit
    finally:
        await container.aclose()
