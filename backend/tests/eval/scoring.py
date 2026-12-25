"""Compare the result of the bot's query with that of the reference query."""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from typing import Any

import sqlglot

Row = Sequence[Any]


def same_result(reference_sql: str, expected: Sequence[Row], actual: Sequence[Row]) -> bool:
    """True if ``actual`` has the rows of ``expected``.

    It may have more columns, in any order. The order of the rows counts only if the reference
    query sorts them. A number may have more decimals than the reference, not another value.
    """
    if len(expected) != len(actual) or not expected:
        return False
    width = len(expected[0])
    ordered = sqlglot.parse_one(reference_sql, dialect="sqlite").args.get("order") is not None
    return any(
        _same_rows(expected, [[row[i] for i in columns] for row in actual], ordered=ordered)
        for columns in itertools.permutations(range(len(actual[0])), width)
    )


def _same_rows(expected: Sequence[Row], actual: Sequence[Row], *, ordered: bool) -> bool:
    if ordered:
        return all(_same_row(e, a) for e, a in zip(expected, actual, strict=True))
    left = list(actual)
    for row in expected:
        match = next((i for i, other in enumerate(left) if _same_row(row, other)), None)
        if match is None:
            return False
        del left[match]
    return True


def _same_row(expected: Row, actual: Row) -> bool:
    return all(_same_value(e, a) for e, a in zip(expected, actual, strict=True))


def _same_value(expected: Any, actual: Any) -> bool:
    if _is_number(expected) and _is_number(actual):
        if isinstance(expected, int):
            return math.isclose(expected, actual, abs_tol=1e-9)
        decimals = len(repr(expected).partition(".")[2])
        return math.isclose(expected, round(actual, decimals), abs_tol=1e-9)
    return str(expected).strip().casefold() == str(actual).strip().casefold()


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)
