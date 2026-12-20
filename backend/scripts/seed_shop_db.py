"""Create the demo shop database (data/shop.db) that Text-to-SQL queries read-only.

Tenant ``demo`` gets the full shop (500 customers, 200 products, 3,000 orders over 18
months, BDT prices); tenant ``acme`` a tiny one, so tenant isolation can be tested. The same
--seed and --today give the same data.

Needs (from backend/):
    .\\tasks.ps1 install          # Faker is a dev dependency (also in the data extra)

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\seed_shop_db.py
    .\\.venv\\Scripts\\python.exe scripts\\seed_shop_db.py --force --seed 7 --today 2026-12-31
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from kbbot.core.config import get_settings
from kbbot.infrastructure.shop.seed import DEFAULT_TENANTS, TABLES, seed_shop_database


def _positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return number


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--path", type=Path, default=None, help="where to write (default: settings db.shop_db_path)"
    )
    parser.add_argument("--seed", type=int, default=42, help="random seed (default 42)")
    parser.add_argument(
        "--today", type=date.fromisoformat, default=None, help="anchor date, YYYY-MM-DD"
    )
    parser.add_argument("--months", type=_positive, default=18, help="order history length")
    parser.add_argument("--force", action="store_true", help="replace an existing database")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    path: Path = args.path or get_settings().db.shop_db_path
    try:
        counts = seed_shop_database(
            path,
            tenants=DEFAULT_TENANTS,
            seed=args.seed,
            today=args.today,
            months=args.months,
            overwrite=args.force,
        )
    except FileExistsError:
        print(f"{path} already exists. Run again with --force to replace it.")
        return 1
    except PermissionError:
        print(f"Cannot replace {path}: is the API (or another program) using it? Stop it first.")
        return 1
    print(f"Created {path}")
    print(f"{'table':<12}" + "".join(f"{tenant:>10}" for tenant in counts))
    for table in TABLES:
        print(f"{table:<12}" + "".join(f"{counts[t][table]:>10,}" for t in counts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
