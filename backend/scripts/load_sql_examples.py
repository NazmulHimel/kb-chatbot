"""Load few-shot Text-to-SQL examples for a tenant (default ``demo``).

* 20 hand-written examples for the shop schema, saved as approved SQL examples.
* Query patterns from gretelai/synthetic_text_to_sql (retail-like domains, read-only queries
  that SQLite can run), indexed as generic examples. ``--no-gretel`` skips the download.

Running it again is safe: hand-written examples keep their ids, admin edits stay, and
examples an admin rejected stay out of the index (``--force`` resets them to the shipped text).

Needs (from backend/):
    .\\tasks.ps1 install-ml      # embedding model (bge-m3)
    .\\tasks.ps1 install-data    # Hugging Face datasets library (not needed with --no-gretel)
    .\\tasks.ps1 migrate

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\load_sql_examples.py --limit 50
    .\\.venv\\Scripts\\python.exe scripts\\load_sql_examples.py --tenant acme --no-gretel
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from collections.abc import Sequence
from typing import Any

from kbbot.application.sql.examples import (
    DEFAULT_GRETEL_DOMAINS,
    GRETEL_DATASET,
    GretelExample,
    select_gretel_examples,
)
from kbbot.application.tenants.ensure_tenant import EnsureTenant
from kbbot.core.config import get_settings
from kbbot.core.container import build_container, use_hf_home
from kbbot.core.errors import DomainError
from kbbot.core.logging import DEFAULT_TENANT_ID, configure_logging
from kbbot.infrastructure.shop.examples import SHOP_EXAMPLES

_TENANT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,35}$")


def _tenant(value: str) -> str:
    if not _TENANT_ID.match(value):
        raise argparse.ArgumentTypeError("1-36 lowercase letters, digits, - or _")
    return value


def _positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return number


def _domains(value: str) -> tuple[str, ...]:
    domains = tuple(d.strip().lower() for d in value.split(",") if d.strip())
    if not domains:
        raise argparse.ArgumentTypeError("give at least one domain")
    return domains


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tenant", type=_tenant, default=DEFAULT_TENANT_ID)
    parser.add_argument("--dataset", default=GRETEL_DATASET, help="Hugging Face dataset id")
    parser.add_argument(
        "--limit", type=_positive, default=100, help="gretel examples to index (default 100)"
    )
    parser.add_argument(
        "--domains",
        type=_domains,
        default=DEFAULT_GRETEL_DOMAINS,
        help=f"comma-separated gretel domains (default: {','.join(DEFAULT_GRETEL_DOMAINS)})",
    )
    parser.add_argument("--seed", type=int, default=42, help="sampling seed for gretel examples")
    parser.add_argument("--no-gretel", action="store_true", help="hand-written examples only")
    parser.add_argument(
        "--force", action="store_true", help="reset hand-written examples to the shipped text"
    )
    return parser.parse_args(argv)


def load_rows(dataset: str, *, domains: Sequence[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Rows of the wanted domains, and every domain of the dataset (to help pick others)."""
    try:
        from datasets import load_dataset
    except ImportError:
        raise SystemExit(
            "The datasets library is missing. Run: .\\tasks.ps1 install-data (or use --no-gretel)"
        ) from None
    rows = load_dataset(dataset, split="train")
    wanted = {d.lower() for d in domains}
    kept = rows.filter(lambda d: str(d).strip().lower() in wanted, input_columns="domain")
    return [dict(row) for row in kept], sorted({str(d) for d in rows.unique("domain")})


async def load(args: argparse.Namespace, gretel: list[GretelExample] | None) -> int:
    container = await build_container(get_settings())
    try:
        if (db := await container.app_db_status()) != "ok":
            print(f"The app database is {db}. Run: .\\tasks.ps1 migrate")
            return 1
        name = "Demo shop" if args.tenant == DEFAULT_TENANT_ID else args.tenant
        await EnsureTenant(container.tenants).execute(args.tenant, name)
        summary = await container.import_sql_examples.execute(
            args.tenant, seeds=SHOP_EXAMPLES, gretel=gretel, force=args.force
        )
    except DomainError as exc:
        print(f"FAILED: {exc.message or exc.code}")
        return 1
    finally:
        await container.aclose()
    print(
        f"Done, tenant {args.tenant!r}: hand-written {summary.added} added, "
        f"{summary.updated} reset, {summary.kept} kept, {summary.set_aside} set aside by an "
        f"admin; {summary.gretel} gretel patterns indexed, {summary.gretel_removed} old ones "
        "removed."
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    configure_logging("WARNING", json=False)
    gretel: list[GretelExample] | None = None  # None: keep the patterns already indexed
    if not args.no_gretel:
        # Before `datasets` is imported, so the download lands in data/hf-cache, not ~/.cache.
        use_hf_home(get_settings())
        print(f"Loading {args.dataset} ...")
        rows, available = load_rows(args.dataset, domains=args.domains)
        gretel = select_gretel_examples(
            rows, limit=args.limit, domains=args.domains, seed=args.seed
        )
        print(f"{len(rows)} rows in {', '.join(args.domains)} -> {len(gretel)} examples kept")
        if not gretel:
            print("No usable examples. Domains in the dataset:\n  " + "\n  ".join(available))
            return 1
    return asyncio.run(load(args, gretel))


if __name__ == "__main__":
    sys.exit(main())
