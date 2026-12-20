"""The demo shop database: volumes, consistency rules, determinism, read-only access."""

import importlib.util
import sqlite3
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest

from kbbot.infrastructure.shop import seed as seed_module
from kbbot.infrastructure.shop.seed import (
    DEFAULT_TENANTS,
    ORDER_STATUSES,
    PAYMENT_METHODS,
    PAYMENT_STATUSES,
    RETURN_STATUSES,
    SHIPMENT_STATUSES,
    TABLES,
    Volumes,
    connect_readonly,
    row_counts,
    seed_shop_database,
)

TODAY = date(2026, 12, 20)
NOW = datetime(2026, 12, 20, 18, 0)
TENANTS = {"demo": Volumes(customers=120, products=60, orders=900), "acme": Volumes(10, 8, 30)}
BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def shop(tmp_path_factory: pytest.TempPathFactory) -> Iterator[sqlite3.Connection]:
    path = tmp_path_factory.mktemp("shop") / "shop.db"
    seed_shop_database(path, tenants=TENANTS, today=TODAY)
    connection = sqlite3.connect(path)
    yield connection
    connection.close()


def one(shop: sqlite3.Connection, sql: str) -> object:
    return shop.execute(sql).fetchone()[0]


def test_every_table_has_a_tenant_column_and_index(shop: sqlite3.Connection) -> None:
    for table in TABLES:
        columns = {row[1]: row for row in shop.execute(f"PRAGMA table_info({table})")}
        assert columns["tenant_id"][3] == 1, f"{table}.tenant_id must be NOT NULL"
        indexes = [row[1] for row in shop.execute(f"PRAGMA index_list({table})")]
        leading = {shop.execute(f"PRAGMA index_info({name})").fetchone()[2] for name in indexes}
        assert "tenant_id" in leading, f"{table} needs an index starting with tenant_id"


def test_volumes_and_tenants(shop: sqlite3.Connection) -> None:
    counts = row_counts(shop)
    for tenant, volumes in TENANTS.items():
        assert counts[tenant]["customers"] == volumes.customers
        assert counts[tenant]["products"] == volumes.products
        assert counts[tenant]["orders"] == volumes.orders
        assert counts[tenant]["payments"] == volumes.orders  # one payment per order
    assert shop.execute("PRAGMA foreign_key_check").fetchall() == []


def test_ids_are_unique_across_tenants_but_order_numbers_repeat(shop: sqlite3.Connection) -> None:
    # Joins on ids can never mix tenants...
    assert one(shop, "SELECT count(DISTINCT tenant_id) FROM orders") == 2
    for table in TABLES:
        assert one(shop, f"SELECT count(*) - count(DISTINCT id) FROM {table}") == 0  # noqa: S608
    # ...while the same order number exists in both shops (a tenant-isolation trap).
    assert (
        one(
            shop,
            "SELECT count(*) FROM orders a JOIN orders b ON a.order_number = b.order_number "
            "AND a.tenant_id = 'demo' AND b.tenant_id = 'acme'",
        )
        == TENANTS["acme"].orders
    )
    # Rows only reference rows of their own tenant.
    assert (
        one(
            shop,
            "SELECT count(*) FROM order_items i JOIN orders o ON o.id = i.order_id "
            "JOIN products p ON p.id = i.product_id "
            "WHERE i.tenant_id != o.tenant_id OR i.tenant_id != p.tenant_id",
        )
        == 0
    )


def test_money_adds_up(shop: sqlite3.Connection) -> None:
    assert (
        one(shop, "SELECT count(*) FROM order_items WHERE line_total != quantity * unit_price") == 0
    )
    assert (
        one(
            shop,
            "SELECT count(*) FROM orders o WHERE abs(o.subtotal - "
            "(SELECT sum(line_total) FROM order_items i WHERE i.order_id = o.id)) > 0.001",
        )
        == 0
    )
    assert (
        one(
            shop,
            "SELECT count(*) FROM orders "
            "WHERE abs(total - (subtotal - discount + shipping_fee)) > 0.001",
        )
        == 0
    )
    assert (
        one(
            shop,
            "SELECT count(*) FROM payments p JOIN orders o ON o.id = p.order_id "
            "WHERE p.amount != o.total",
        )
        == 0
    )
    assert one(shop, "SELECT count(*) FROM orders WHERE discount < 0 OR discount > subtotal") == 0
    assert one(shop, "SELECT count(*) FROM products WHERE price <= 0") == 0
    fees = {row[0] for row in shop.execute("SELECT DISTINCT shipping_fee FROM orders")}
    assert fees <= {0.0, 60.0, 120.0}
    assert (
        one(
            shop, "SELECT count(*) FROM orders WHERE shipping_fee = 60 AND shipping_city != 'Dhaka'"
        )
        == 0
    )


def test_statuses_use_the_documented_values(shop: sqlite3.Connection) -> None:
    checks = {
        "SELECT DISTINCT status FROM orders": ORDER_STATUSES,
        "SELECT DISTINCT method FROM payments": PAYMENT_METHODS,
        "SELECT DISTINCT status FROM payments": PAYMENT_STATUSES,
        "SELECT DISTINCT status FROM shipments": SHIPMENT_STATUSES,
        "SELECT DISTINCT status FROM returns": RETURN_STATUSES,
    }
    for sql, allowed in checks.items():
        assert {row[0] for row in shop.execute(sql)} <= set(allowed), sql
    seen = {row[0] for row in shop.execute("SELECT DISTINCT status FROM orders")}
    assert {"delivered", "cancelled", "returned"} <= seen


def test_each_order_follows_one_timeline(shop: sqlite3.Connection) -> None:
    rule_breaks = {
        "order in the future or outside 18 months": (
            "SELECT count(*) FROM orders WHERE order_date >= '2026-12-20 18:00:00' "
            "OR order_date < '2025-06-01'"
        ),
        "shipment for an order that never shipped": (
            "SELECT count(*) FROM shipments s JOIN orders o ON o.id = s.order_id "
            "WHERE o.status IN ('pending', 'processing', 'cancelled')"
        ),
        "shipped order without a shipment": (
            "SELECT count(*) FROM orders o WHERE o.status IN ('shipped', 'delivered', 'returned') "
            "AND NOT EXISTS (SELECT 1 FROM shipments s WHERE s.order_id = o.id)"
        ),
        "delivered order not delivered": (
            "SELECT count(*) FROM orders o JOIN shipments s ON s.order_id = o.id "
            "WHERE o.status IN ('delivered', 'returned') "
            "AND (s.status != 'delivered' OR s.delivered_at IS NULL)"
        ),
        "dates out of order": (
            "SELECT count(*) FROM shipments s JOIN orders o ON o.id = s.order_id "
            "WHERE s.shipped_at <= o.order_date OR s.delivered_at <= s.shipped_at "
            "OR s.delivered_at > '2026-12-20 18:00:00'"
        ),
        "cash collected before delivery": (
            "SELECT count(*) FROM payments p JOIN orders o ON o.id = p.order_id "
            "WHERE p.method = 'cash_on_delivery' AND p.status = 'paid' "
            "AND o.status NOT IN ('delivered', 'returned')"
        ),
        "cancelled order without cancel time": (
            "SELECT count(*) FROM orders WHERE (status = 'cancelled') != (cancelled_at IS NOT NULL)"
        ),
        "paid without a time": (
            "SELECT count(*) FROM payments WHERE (status IN ('paid', 'refunded')) "
            "!= (paid_at IS NOT NULL)"
        ),
        "return without delivery": (
            "SELECT count(*) FROM returns r JOIN shipments s ON s.order_id = r.order_id "
            "WHERE s.delivered_at IS NULL OR r.requested_at <= s.delivered_at"
        ),
        "returned order without an accepted return": (
            "SELECT count(*) FROM orders o WHERE (o.status = 'returned') != EXISTS ("
            "SELECT 1 FROM returns r WHERE r.order_id = o.id "
            "AND r.status IN ('approved', 'refunded'))"
        ),
        "refund on a rejected or open return": (
            "SELECT count(*) FROM returns WHERE (refund_amount IS NOT NULL) "
            "!= (status IN ('approved', 'refunded'))"
        ),
        "returned item from another order": (
            "SELECT count(*) FROM returns r JOIN order_items i ON i.id = r.order_item_id "
            "WHERE i.order_id != r.order_id"
        ),
        "customer ordered before registering": (
            "SELECT count(*) FROM orders o JOIN customers c ON c.id = o.customer_id "
            "WHERE c.created_at > o.order_date "
            "AND c.created_at > "
            "(SELECT min(created_at) FROM customers WHERE tenant_id = o.tenant_id)"
        ),
    }
    broken = {name: one(shop, sql) for name, sql in rule_breaks.items()}
    assert broken == dict.fromkeys(rule_breaks, 0)


def test_the_default_volumes_match_the_spec(tmp_path: Path) -> None:
    counts = seed_shop_database(tmp_path / "shop.db", today=TODAY)
    demo = counts["demo"]
    assert (demo["customers"], demo["products"], demo["orders"]) == (500, 200, 3000)
    assert set(counts) == set(DEFAULT_TENANTS) == {"demo", "acme"}
    assert counts["acme"]["orders"] < 100
    with sqlite3.connect(tmp_path / "shop.db") as connection:
        average = one(connection, "SELECT avg(total) FROM orders WHERE tenant_id = 'demo'")
        oldest = one(connection, "SELECT min(order_date) FROM orders")
    assert 1000 < float(str(average)) < 10000  # a realistic basket in BDT
    assert str(oldest) >= str(NOW - timedelta(days=549))  # 18 months


def dump(path: Path) -> list[tuple[object, ...]]:
    with sqlite3.connect(path) as connection:
        query = "SELECT * FROM {} ORDER BY id"
        return [row for t in TABLES for row in connection.execute(query.format(t))]


def test_same_seed_same_data(tmp_path: Path) -> None:
    small = {"demo": Volumes(30, 20, 100)}
    seed_shop_database(tmp_path / "a.db", tenants=small, today=TODAY, seed=1)
    seed_shop_database(tmp_path / "b.db", tenants=small, today=TODAY, seed=1)
    seed_shop_database(tmp_path / "c.db", tenants=small, today=TODAY, seed=2)
    assert dump(tmp_path / "a.db") == dump(tmp_path / "b.db")
    assert dump(tmp_path / "a.db") != dump(tmp_path / "c.db")


def test_existing_files_are_kept_unless_overwrite(tmp_path: Path) -> None:
    path = tmp_path / "shop.db"
    small = {"demo": Volumes(5, 5, 5)}
    seed_shop_database(path, tenants=small, today=TODAY)
    with pytest.raises(FileExistsError):
        seed_shop_database(path, tenants=small, today=TODAY)
    seed_shop_database(path, tenants={"demo": Volumes(6, 5, 5)}, today=TODAY, overwrite=True)
    assert dump(path)  # replaced, still readable
    with sqlite3.connect(path) as connection:
        assert one(connection, "SELECT count(*) FROM customers") == 6
    assert sorted(p.name for p in tmp_path.iterdir()) == ["shop.db"]  # no leftovers


def test_a_failed_run_leaves_no_file(tmp_path: Path) -> None:
    path = tmp_path / "shop.db"
    with pytest.raises(ValueError, match="at most"):
        seed_shop_database(path, tenants={"demo": Volumes(5, 10_000, 5)}, today=TODAY)
    assert list(tmp_path.iterdir()) == []


def test_a_locked_target_keeps_the_old_file_and_leaves_no_leftovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows the final move fails while the API still has shop.db open."""
    path = tmp_path / "shop.db"
    seed_shop_database(path, tenants={"demo": Volumes(5, 5, 5)}, today=TODAY)
    before = dump(path)

    def locked(src: object, dst: object) -> None:
        raise PermissionError("The process cannot access the file")

    monkeypatch.setattr(seed_module.os, "replace", locked)
    with pytest.raises(PermissionError):
        seed_shop_database(path, tenants={"demo": Volumes(7, 5, 5)}, today=TODAY, overwrite=True)
    assert dump(path) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["shop.db"]


@pytest.mark.parametrize("folder", ["with space", "a#b", "50%off", "x&y=z"])
def test_read_only_uri_survives_special_characters(tmp_path: Path, folder: str) -> None:
    path = tmp_path / folder / "shop.db"
    seed_shop_database(path, tenants={"demo": Volumes(3, 3, 4)}, today=TODAY)
    connection = connect_readonly(path)
    try:
        assert one(connection, "SELECT count(*) FROM orders") == 4
    finally:
        connection.close()


@pytest.mark.parametrize(
    "kwargs",
    [{"tenants": {}}, {"months": 0}],
)
def test_invalid_arguments(tmp_path: Path, kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=r"needed|must be"):
        seed_shop_database(tmp_path / "shop.db", today=TODAY, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="must be > 0"):
        Volumes(0, 1, 1)


def test_read_only_connection_refuses_writes(tmp_path: Path) -> None:
    path = tmp_path / "with space" / "shop.db"  # the project path has spaces too
    seed_shop_database(path, tenants={"demo": Volumes(5, 5, 5)}, today=TODAY)
    connection = connect_readonly(path)
    try:
        assert one(connection, "SELECT count(*) FROM orders") == 5
        writes = ("DELETE FROM orders", "CREATE TABLE x (y)", "UPDATE products SET price = 1")
        for statement in writes:
            with pytest.raises(sqlite3.OperationalError):
                connection.execute(statement)
    finally:
        connection.close()
    with pytest.raises(FileNotFoundError):
        connect_readonly(tmp_path / "missing.db")


# --------------------------------------------------------------------------- script


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "seed_shop_db", BACKEND / "scripts" / "seed_shop_db.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_creates_and_refuses_to_overwrite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = load_script()
    path = tmp_path / "shop.db"
    args = ["--path", str(path), "--today", "2026-12-20", "--months", "3"]
    assert script.main(args) == 0
    assert "3,000" in capsys.readouterr().out
    assert script.main(args) == 1
    assert "--force" in capsys.readouterr().out
    assert script.main([*args, "--force", "--seed", "7"]) == 0
    for bad in (["--today", "yesterday"], ["--months", "0"]):
        with pytest.raises(SystemExit):
            script.parse_args(bad)
