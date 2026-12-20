"""The hand-written SQL examples run on the demo shop schema and follow their own rules."""

import re
from datetime import date
from pathlib import Path

import pytest

from kbbot.infrastructure.shop.examples import SHOP_EXAMPLES, ShopExample
from kbbot.infrastructure.shop.seed import TABLES, Volumes, seed_shop_database
from kbbot.infrastructure.shop.sqlite_shop_db import SqliteShopDatabase


@pytest.fixture(scope="module")
def shop(tmp_path_factory: pytest.TempPathFactory) -> SqliteShopDatabase:
    path: Path = tmp_path_factory.mktemp("shop") / "shop.db"
    # One tenant: the examples have no tenant filter (the validator adds it in 8.5).
    # Seeded up to today, because the examples use date('now').
    seed_shop_database(
        path, tenants={"demo": Volumes(customers=100, products=50, orders=800)}, today=date.today()
    )
    return SqliteShopDatabase(path)


@pytest.mark.parametrize("example", SHOP_EXAMPLES, ids=lambda e: e.key)
async def test_example_runs_and_finds_rows(shop: SqliteShopDatabase, example: ShopExample) -> None:
    result = await shop.execute_readonly(example.sql)
    assert result.rows, example.key
    assert not result.truncated


@pytest.mark.parametrize("example", SHOP_EXAMPLES, ids=lambda e: e.key)
def test_example_follows_the_rules(example: ShopExample) -> None:
    sql = example.sql.lower()
    assert "tenant_id" not in sql
    assert re.match(r"\s*(select|with)\b", sql)
    assert ";" not in sql
    assert not re.search(r"\b(email|phone|address)\b", sql)
    used = set(re.findall(r"\b(?:from|join)\s+([a-z_]+)", sql))
    assert used <= set(TABLES) | {"monthly"}, used  # "monthly" is a CTE


async def test_no_example_returns_customer_names(shop: SqliteShopDatabase) -> None:
    for example in SHOP_EXAMPLES:
        if re.search(r"\bcustomers\b", example.sql):
            result = await shop.execute_readonly(example.sql)
            assert "name" not in result.columns, example.key
