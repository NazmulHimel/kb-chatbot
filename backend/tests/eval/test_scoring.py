"""Which query results count as the same."""

import pytest

from tests.eval.scoring import same_result

ONE = "SELECT COUNT(*) FROM orders"
SORTED = "SELECT name FROM products ORDER BY price DESC LIMIT 2"


@pytest.mark.parametrize(
    ("sql", "expected", "actual", "same"),
    [
        (ONE, [(191,)], [(191,)], True),
        (ONE, [(191,)], [(191.0,)], True),
        (ONE, [(191,)], [(177,)], False),
        (ONE, [(191,)], [(191.4,)], False),
        (ONE, [(191,)], [("191",)], True),
        (ONE, [(191,)], [], False),
        (ONE, [(191,)], [(191,), (3,)], False),
        (ONE, [], [], False),
        # More columns, in another order
        (ONE, [("shipped", 1410.0)], [("ORD-1", 1410, "2026", "Shipped")], True),
        (ONE, [("shipped", 1410.0)], [("ORD-1", 1410, "2026", "delivered")], False),
        (ONE, [("a", 1)], [("a",)], False),
        (ONE, [(5, 5)], [(5, 6)], False),  # one column does not count twice
        # The pairs must belong together
        (ONE, [("a", 1), ("b", 2)], [(2, "b"), (1, "a")], True),
        (ONE, [("a", 1), ("b", 2)], [(1, "b"), (2, "a")], False),
        (ONE, [("a",), ("a",), ("b",)], [("a",), ("b",), ("b",)], False),
        # As many decimals as the reference
        (ONE, [(2.8,)], [(2.7865,)], True),
        (ONE, [(2.8,)], [(2.74,)], False),
        (ONE, [(2.8,)], [(0.028,)], False),
        (ONE, [(None,)], [(0,)], False),
        # The order counts only if the reference sorts
        (SORTED, [("a",), ("b",)], [("a",), ("b",)], True),
        (SORTED, [("a",), ("b",)], [("b",), ("a",)], False),
        ("SELECT name FROM products", [("a",), ("b",)], [("b",), ("a",)], True),
    ],
)
def test_same_result(
    sql: str, expected: list[tuple[object]], actual: list[tuple[object]], same: bool
) -> None:
    assert same_result(sql, expected, actual) is same
