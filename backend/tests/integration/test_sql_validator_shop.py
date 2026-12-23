"""Validated queries on a real two-tenant shop: each tenant sees exactly its own rows.

The seed generates each tenant from its own random stream, so a database holding only
``acme`` has the same rows as the ``acme`` part of a database holding both tenants (only the
integer ids differ). A query validated for ``acme`` must therefore give the same result on
both databases; any row from ``demo`` would change it.
"""

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from kbbot.application.sql.schema_catalog import readable_columns
from kbbot.application.sql.validator import SQLValidator
from kbbot.core.errors import SQLExecutionFailed
from kbbot.infrastructure.shop.examples import SHOP_EXAMPLES
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from kbbot.infrastructure.shop.sqlite_shop_db import SqliteShopDatabase

TODAY = date(2026, 12, 20)
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)  # 15:00 in Dhaka
VOLUMES = {"demo": Volumes(60, 40, 400), "acme": Volumes(30, 25, 150)}
ROW_LIMIT = 200

HAND_MADE = {
    "join": "SELECT p.brand, SUM(oi.quantity) FROM order_items oi "
    "JOIN products p ON p.id = oi.product_id GROUP BY p.brand ORDER BY 1",
    "left_join": "SELECT o.order_number, s.courier FROM orders o "
    "LEFT JOIN shipments s ON s.order_id = o.id ORDER BY o.order_number",
    "right_side_filter": "SELECT COUNT(*) FROM customers c "
    "LEFT JOIN orders o ON o.customer_id = c.id WHERE o.id IS NULL",
    "subquery": "SELECT COUNT(*) FROM products "
    "WHERE id NOT IN (SELECT product_id FROM order_items)",
    "correlated": "SELECT c.city, (SELECT COUNT(*) FROM orders o WHERE o.customer_id = c.id) AS n "
    "FROM customers c ORDER BY c.city, n",
    "cte_union": "WITH paid AS (SELECT order_id FROM payments WHERE status = 'paid') "
    "SELECT 'paid', COUNT(*) FROM paid UNION ALL SELECT 'returned', COUNT(*) FROM returns",
    "no_join_condition": "SELECT COUNT(*) FROM categories, categories AS c2",
    "today": "SELECT COUNT(*) FROM orders WHERE order_date >= date('now', '-30 days')",
}


def _seed(path: Path, tenants: dict[str, Volumes]) -> SqliteShopDatabase:
    seed_shop_database(path, tenants=tenants, today=TODAY)
    return SqliteShopDatabase(path, row_limit=ROW_LIMIT)


@pytest.fixture(scope="module")
def shops(tmp_path_factory: pytest.TempPathFactory) -> dict[str, SqliteShopDatabase]:
    root = tmp_path_factory.mktemp("shops")
    return {
        "both": _seed(root / "both.db", VOLUMES),
        **{tenant: _seed(root / f"{tenant}.db", {tenant: VOLUMES[tenant]}) for tenant in VOLUMES},
    }


@pytest.fixture(scope="module")
def validator() -> SQLValidator:
    return SQLValidator(row_limit=ROW_LIMIT, timezone=ZoneInfo("Asia/Dhaka"))


@pytest.fixture(scope="module")
def columns(shops: dict[str, SqliteShopDatabase]) -> dict[str, tuple[str, ...]]:
    """What the app lets model-written SQL see: every column but the personal ones."""
    schema = asyncio.run(shops["both"].get_schema())
    return readable_columns({table.name: table for table in schema})


QUERIES = {**{e.key: e.sql for e in SHOP_EXAMPLES}, **HAND_MADE}


@pytest.mark.parametrize("tenant", sorted(VOLUMES))
@pytest.mark.parametrize("name", sorted(QUERIES))
async def test_a_tenant_sees_only_its_own_rows(
    shops: dict[str, SqliteShopDatabase],
    validator: SQLValidator,
    columns: dict[str, tuple[str, ...]],
    name: str,
    tenant: str,
) -> None:
    query = validator.validate(QUERIES[name], tenant_id=tenant, tables=columns, now=NOW)
    shared = await shops["both"].execute_readonly(query.sql, params=query.params)
    alone = await shops[tenant].execute_readonly(query.sql, params=query.params)
    assert shared.rows == alone.rows, name


async def test_the_tenants_really_differ(
    shops: dict[str, SqliteShopDatabase],
    validator: SQLValidator,
    columns: dict[str, tuple[str, ...]],
) -> None:
    sql = "SELECT COUNT(*) FROM orders"
    counts = {}
    for tenant in VOLUMES:
        query = validator.validate(sql, tenant_id=tenant, tables=columns, now=NOW)
        counts[tenant] = (await shops["both"].execute_readonly(query.sql, params=query.params)).rows
    assert counts == {"demo": ((400,),), "acme": ((150,),)}


async def test_now_is_bound_to_the_shops_local_time(
    shops: dict[str, SqliteShopDatabase],
    validator: SQLValidator,
    columns: dict[str, tuple[str, ...]],
) -> None:
    query = validator.validate(
        "SELECT date('now'), CURRENT_TIMESTAMP, strftime('%H', 'now', 'localtime')",
        tenant_id="demo",
        tables=columns,
        now=datetime(2026, 11, 30, 20, 30, tzinfo=UTC),
    )
    result = await shops["both"].execute_readonly(query.sql, params=query.params)
    assert result.rows == (("2026-12-01", "2026-12-01 02:30:00", "02"),)


async def test_the_row_cap_reports_truncation(
    shops: dict[str, SqliteShopDatabase],
    validator: SQLValidator,
    columns: dict[str, tuple[str, ...]],
) -> None:
    every = validator.validate("SELECT id FROM orders", tenant_id="demo", tables=columns, now=NOW)
    result = await shops["both"].execute_readonly(every.sql, params=every.params)
    assert (result.row_count, result.truncated) == (ROW_LIMIT, True)

    sql = "SELECT id FROM orders ORDER BY total DESC LIMIT 10"
    top = validator.validate(sql, tenant_id="demo", tables=columns, now=NOW)
    result = await shops["both"].execute_readonly(top.sql, params=top.params)
    assert (result.row_count, result.truncated) == (10, False)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT email FROM customers",
        "SELECT COUNT(*) FROM customers WHERE phone LIKE '01%'",
        "SELECT c.city FROM customers c JOIN orders o ON o.customer_id = c.id WHERE c.name = 'x'",
        "SELECT tracking_number FROM shipments",
    ],
)
async def test_personal_columns_cannot_be_read_even_to_filter(
    shops: dict[str, SqliteShopDatabase],
    validator: SQLValidator,
    columns: dict[str, tuple[str, ...]],
    sql: str,
) -> None:
    query = validator.validate(sql, tenant_id="demo", tables=columns, now=NOW)
    with pytest.raises(SQLExecutionFailed) as failed:
        await shops["both"].execute_readonly(query.sql, params=query.params)
    assert "no such column" in (failed.value.detail or "")


async def test_select_star_on_customers_shows_no_personal_data(
    shops: dict[str, SqliteShopDatabase],
    validator: SQLValidator,
    columns: dict[str, tuple[str, ...]],
) -> None:
    query = validator.validate("SELECT * FROM customers", tenant_id="demo", tables=columns, now=NOW)
    result = await shops["both"].execute_readonly(query.sql, params=query.params)
    assert result.row_count > 0
    assert {"email", "phone", "name"}.isdisjoint(result.columns)
    assert "city" in result.columns
