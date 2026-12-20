"""Load the Bitext customer-support dataset as FAQ documents for a tenant (default ``demo``).

Rows are grouped by intent into one FAQ document each (question variants + one answer) and
ingested like any other document. Running it again skips unchanged documents.

Needs (from backend/):
    .\\tasks.ps1 install-ml      # embedding model (bge-m3; downloaded on first use, ~2 GB)
    .\\tasks.ps1 install-data    # Hugging Face datasets library
    .\\tasks.ps1 migrate

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\load_hf_datasets.py --limit 2000
    .\\.venv\\Scripts\\python.exe scripts\\load_hf_datasets.py --tenant acme --questions 10 --force
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from collections.abc import Sequence
from typing import Any

from kbbot.application.ingestion.faq import FaqDocument, build_faq_documents
from kbbot.application.ingestion.ingest_document import IngestStatus
from kbbot.application.tenants.ensure_tenant import EnsureTenant
from kbbot.core.config import get_settings
from kbbot.core.container import build_container, use_hf_home
from kbbot.core.errors import DomainError
from kbbot.core.logging import DEFAULT_TENANT_ID, configure_logging

DEFAULT_DATASET = "bitext/Bitext-customer-support-llm-chatbot-training-dataset"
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


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dataset", default=DEFAULT_DATASET, help="Hugging Face dataset id")
    parser.add_argument("--tenant", type=_tenant, default=DEFAULT_TENANT_ID)
    parser.add_argument(
        "--limit", type=_positive, default=None, help="use at most this many rows (sampled)"
    )
    parser.add_argument(
        "--questions", type=_positive, default=8, help="question variants per FAQ (default 8)"
    )
    parser.add_argument("--seed", type=int, default=42, help="sampling seed for --limit")
    parser.add_argument("--force", action="store_true", help="re-ingest unchanged documents")
    return parser.parse_args(argv)


def load_rows(dataset: str, *, limit: int | None, seed: int) -> list[dict[str, Any]]:
    """Download (or reuse the cached) training split; sample ``limit`` rows across intents."""
    try:
        from datasets import load_dataset
    except ImportError:
        raise SystemExit(
            "The datasets library is missing. Run: .\\tasks.ps1 install-data"
        ) from None
    rows = load_dataset(dataset, split="train")
    if limit is not None and limit < len(rows):
        # Rows are stored grouped by intent: shuffle first so a small limit still covers them.
        rows = rows.shuffle(seed=seed).select(range(limit))
    return [dict(row) for row in rows]


async def ingest(args: argparse.Namespace, faqs: list[FaqDocument]) -> int:
    settings = get_settings()
    container = await build_container(settings)
    try:
        if (db := await container.app_db_status()) != "ok":
            print(f"The app database is {db}. Run: .\\tasks.ps1 migrate")
            return 1
        name = "Demo shop" if args.tenant == DEFAULT_TENANT_ID else args.tenant
        await EnsureTenant(container.tenants).execute(args.tenant, name)

        def progress(faq: FaqDocument, status: IngestStatus) -> None:
            print(f"  {status.value:<8} {faq.title} ({faq.rows} rows)")

        summary = await container.import_faq_documents.execute(
            args.tenant, dataset=args.dataset, faqs=faqs, force=args.force, on_progress=progress
        )
    except DomainError as exc:
        print(f"FAILED: {exc.message or exc.code}")
        return 1
    finally:
        await container.aclose()
    print(
        f"Done: {summary.ingested} ingested ({summary.chunks} chunks), "
        f"{summary.skipped} unchanged, tenant {args.tenant!r}."
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    configure_logging("WARNING", json=False)
    # Before `datasets` is imported, so the download lands in data/hf-cache, not ~/.cache.
    use_hf_home(get_settings())
    print(f"Loading {args.dataset} ...")
    rows = load_rows(args.dataset, limit=args.limit, seed=args.seed)
    faqs = build_faq_documents(rows, max_questions=args.questions)
    print(f"{len(rows)} rows -> {len(faqs)} FAQ documents")
    if not faqs:
        print("No rows with an intent, a question and an answer were found.")
        return 1
    return asyncio.run(ingest(args, faqs))


if __name__ == "__main__":
    sys.exit(main())
