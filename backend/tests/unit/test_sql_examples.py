"""Few-shot SQL examples: gretel row selection, vector records and the import use case."""

import importlib.util
import os
import random
import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from kbbot.application.sql.examples import (
    MAX_CONTEXT_CHARS,
    ORIGIN_GRETEL,
    ORIGIN_TENANT,
    GretelExample,
    ImportSqlExamples,
    gretel_example,
    gretel_vector_id,
    seed_example_id,
    select_gretel_examples,
    sql_example_record,
)
from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import KnowledgeKind, ReviewStatus, SQLExample
from kbbot.infrastructure.shop.examples import SHOP_EXAMPLES, ShopExample
from tests.fakes import FakeEmbedder, InMemoryKnowledgeRepository, InMemoryVectorStore

CONTEXT = (
    "CREATE TABLE sales (id INT, store VARCHAR(20), amount DECIMAL(10,2)); "
    "INSERT INTO sales VALUES (1, 'A', 10.5), (2, 'B', 20);"
)


def row(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": 1,
        "domain": "retail",
        "sql_task_type": "analytics and reporting",
        "sql_complexity": "aggregation",
        "sql_prompt": "What is the  total amount per store?",
        "sql": "SELECT store, SUM(amount) FROM sales GROUP BY store;",
        "sql_context": CONTEXT,
    }
    return base | overrides


# --------------------------------------------------------------------------- gretel rows


def test_a_usable_row_keeps_only_the_create_statements() -> None:
    example = gretel_example(row(), domains=["retail"])
    assert example == GretelExample(
        id=1,
        question="What is the total amount per store?",
        sql="SELECT store, SUM(amount) FROM sales GROUP BY store",
        context="CREATE TABLE sales (id INT, store VARCHAR(20), amount DECIMAL(10,2));",
        domain="retail",
        complexity="aggregation",
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"domain": "healthcare"},
        {"sql_task_type": "data manipulation"},
        {"sql": "DELETE FROM sales WHERE id = 1"},
        {"sql": "UPDATE sales SET amount = 0"},
        {"sql": "SELECT 1; DROP TABLE sales"},
        {"sql": "SELECT * FROM sales WHERE sale_date >= DATE_SUB(NOW(), INTERVAL 1 MONTH)"},
        {"sql": "SELECT YEAR(sale_date), SUM(amount) FROM sales GROUP BY 1"},
        {"sql": "SELECT EXTRACT(MONTH FROM sale_date) FROM sales"},
        {"sql": "SELECT MAX(price) FROM sales WHERE QUARTER(sale_date) = 1"},
        {"sql": "SELECT WEEK(sale_date), SUM(amount) FROM sales GROUP BY 1"},
        {"sql": "SELECT TOP 5 * FROM sales"},
        {"sql": "SELECT amount::int FROM sales"},
        {"sql": "SELECT * FROM sales WHERE store ILIKE 'a%'"},
        {"sql_prompt": "  "},
        {"sql_context": "INSERT INTO sales VALUES (1, 'A', 1);"},
        {"sql_context": "CREATE TABLE t (" + "c INT, " * 400 + "d INT);"},
        {"id": None},
    ],
)
def test_unusable_rows_are_skipped(overrides: dict[str, Any]) -> None:
    assert gretel_example(row(**overrides), domains=["retail"]) is None


def test_sqlite_friendly_queries_are_kept() -> None:
    for sql in (
        "WITH t AS (SELECT store, SUM(amount) AS s FROM sales GROUP BY store) SELECT * FROM t",
        "SELECT store, RANK() OVER (ORDER BY amount DESC) FROM sales",
        "SELECT * FROM sales WHERE sale_date >= DATE('now', '-1 month')",
        "SELECT store_day, amount FROM sales",  # 'day' inside a name is fine
    ):
        assert gretel_example(row(sql=sql), domains=["retail"]) is not None, sql


def test_domains_match_without_case() -> None:
    assert gretel_example(row(domain="Fashion Retail"), domains=["fashion retail"]) is not None


def dataset(count: int) -> list[dict[str, Any]]:
    complexities = ["basic SQL"] * 6 + ["single join", "window functions", "CTEs", "subqueries"]
    return [
        row(id=i, sql_prompt=f"Question number {i}?", sql_complexity=complexities[i % 10])
        for i in range(count)
    ]


def test_selection_spreads_across_complexities() -> None:
    picked = select_gretel_examples(dataset(200), limit=10)
    assert len(picked) == 10
    counts = Counter(e.complexity for e in picked)
    assert set(counts) == {"basic SQL", "single join", "window functions", "CTEs", "subqueries"}
    assert max(counts.values()) == 2


def test_selection_is_stable_and_grows_by_appending() -> None:
    rows = dataset(200)
    shuffled = rows[:]
    random.Random(7).shuffle(shuffled)
    small = select_gretel_examples(rows, limit=10)
    assert select_gretel_examples(shuffled, limit=10) == small
    assert {e.id for e in small} <= {e.id for e in select_gretel_examples(rows, limit=25)}
    assert select_gretel_examples(rows, limit=10, seed=1) != small


def test_selection_drops_repeated_questions_and_stops_when_rows_run_out() -> None:
    rows = [row(id=5, sql_prompt="Same?"), row(id=3, sql_prompt="same?"), row(id=9)]
    picked = select_gretel_examples(rows, limit=10)
    assert sorted(e.id for e in picked) == [3, 9]


def test_long_contexts_are_measured_after_dropping_inserts() -> None:
    inserts = " ".join(f"INSERT INTO sales VALUES ({i}, 'x', 1);" for i in range(200))  # noqa: S608
    assert len(CONTEXT + inserts) > MAX_CONTEXT_CHARS
    assert gretel_example(row(sql_context=CONTEXT + inserts), domains=["retail"]) is not None


# --------------------------------------------------------------------------- records


def test_records_index_the_question_and_carry_the_sql() -> None:
    example = SQLExample(tenant_id="demo", question="How many orders?", sql="SELECT 1")
    record = sql_example_record(example, [0.5, 0.5])
    assert (record.id, record.kind, record.text) == (
        example.id,
        KnowledgeKind.SQL_EXAMPLE,
        "How many orders?",
    )
    assert record.metadata == {
        "origin": ORIGIN_TENANT,
        "question": "How many orders?",
        "sql": "SELECT 1",
    }


def test_seed_ids_are_stable_per_tenant_and_key() -> None:
    assert seed_example_id("demo", "a") == seed_example_id("demo", "a")
    assert (
        len(
            {
                seed_example_id("demo", "a"),
                seed_example_id("acme", "a"),
                seed_example_id("demo", "b"),
            }
        )
        == 3
    )
    assert len(seed_example_id("demo", "a")) == 36


# --------------------------------------------------------------------------- import


class Env:
    def __init__(self, batch_size: int = 32) -> None:
        self.knowledge = InMemoryKnowledgeRepository()
        self.embedder = FakeEmbedder(dimension=64)
        self.vectors = InMemoryVectorStore()
        self.use_case = ImportSqlExamples(
            knowledge=self.knowledge,
            embedder=self.embedder,
            vectors=self.vectors,
            batch_size=batch_size,
        )

    def example(self, key: str) -> SQLExample:
        return self.knowledge.examples[seed_example_id("demo", key)]


SEEDS = (
    ShopExample("count_orders", "How many orders do we have?", "SELECT COUNT(*) FROM orders"),
    ShopExample(
        "cities", "Which cities do we ship to?", "SELECT DISTINCT shipping_city FROM orders"
    ),
)
PATTERNS = [
    gretel_example(row(id=i, sql_prompt=f"Pattern {i}?"), domains=["retail"]) for i in (1, 2)
]


def patterns() -> list[GretelExample]:
    return [p for p in PATTERNS if p is not None]


async def test_first_run_adds_approved_examples_and_indexes_everything() -> None:
    env = Env()
    summary = await env.use_case.execute("demo", seeds=SEEDS, gretel=patterns())
    assert (summary.added, summary.kept, summary.gretel) == (2, 0, 2)
    example = env.example("count_orders")
    assert (example.status, example.question) == (
        ReviewStatus.APPROVED,
        "How many orders do we have?",
    )
    record = env.vectors.records[example.id]
    assert record.metadata["origin"] == ORIGIN_TENANT
    gretel = env.vectors.records[gretel_vector_id("demo", 1)]
    assert (gretel.kind, gretel.tenant_id, gretel.metadata["origin"]) == (
        KnowledgeKind.SQL_EXAMPLE,
        "demo",
        ORIGIN_GRETEL,
    )
    assert gretel.metadata["context"].startswith("CREATE TABLE sales")
    assert len(env.vectors.records) == 4


async def test_running_again_keeps_examples_and_admin_edits() -> None:
    env = Env()
    await env.use_case.execute("demo", seeds=SEEDS)
    edited = replace(env.example("count_orders"), sql="SELECT COUNT(*) AS n FROM orders")
    await env.knowledge.save_sql_example(edited)
    summary = await env.use_case.execute("demo", seeds=SEEDS)
    assert (summary.added, summary.kept) == (0, 2)
    assert len(env.knowledge.examples) == 2
    assert env.example("count_orders").sql == "SELECT COUNT(*) AS n FROM orders"
    assert env.vectors.records[edited.id].metadata["sql"] == "SELECT COUNT(*) AS n FROM orders"


async def test_examples_an_admin_set_aside_stay_out_of_the_index() -> None:
    env = Env()
    await env.use_case.execute("demo", seeds=SEEDS)
    rejected = replace(env.example("cities"), status=ReviewStatus.REJECTED)
    await env.knowledge.save_sql_example(rejected)
    summary = await env.use_case.execute("demo", seeds=SEEDS)
    assert (summary.kept, summary.set_aside) == (1, 1)
    assert rejected.id not in env.vectors.records
    assert env.example("cities").status is ReviewStatus.REJECTED


async def test_force_resets_to_the_shipped_examples() -> None:
    env = Env()
    await env.use_case.execute("demo", seeds=SEEDS)
    await env.knowledge.save_sql_example(
        replace(env.example("cities"), status=ReviewStatus.REJECTED)
    )
    await env.knowledge.save_sql_example(replace(env.example("count_orders"), sql="SELECT 2"))
    summary = await env.use_case.execute("demo", seeds=SEEDS, force=True)
    assert (summary.updated, summary.kept) == (2, 0)
    assert env.example("cities").status is ReviewStatus.APPROVED
    assert env.example("count_orders").sql == "SELECT COUNT(*) FROM orders"
    assert env.vectors.records[env.example("cities").id].text == "Which cities do we ship to?"
    again = await env.use_case.execute("demo", seeds=SEEDS, force=True)
    assert (again.updated, again.kept) == (0, 2)


async def test_examples_are_per_tenant() -> None:
    env = Env()
    await env.use_case.execute("demo", seeds=SEEDS)
    await env.use_case.execute("acme", seeds=SEEDS)
    assert len(await env.knowledge.list_sql_examples("acme")) == 2
    assert {r.tenant_id for r in env.vectors.records.values()} == {"demo", "acme"}


class FailingKnowledge(InMemoryKnowledgeRepository):
    async def save_sql_example(self, example: SQLExample) -> None:
        raise RuntimeError("database is locked")


async def test_vectors_are_written_before_rows_so_a_rerun_heals() -> None:
    env = Env()
    failing = ImportSqlExamples(
        knowledge=FailingKnowledge(), embedder=env.embedder, vectors=env.vectors
    )
    with pytest.raises(RuntimeError):
        await failing.execute("demo", seeds=SEEDS)
    assert len(env.vectors.records) == 2  # vectors without rows: SQL generation skips them
    summary = await env.use_case.execute("demo", seeds=SEEDS)
    assert summary.added == 2
    assert set(env.vectors.records) == set(env.knowledge.examples)


async def test_a_new_pattern_selection_replaces_the_old_one() -> None:
    env = Env()
    first = [
        p
        for p in (
            gretel_example(row(id=i, sql_prompt=f"P{i}?"), domains=["retail"]) for i in range(1, 6)
        )
        if p
    ]
    await env.use_case.execute("demo", seeds=SEEDS, gretel=first)
    await env.use_case.execute("acme", gretel=first)
    summary = await env.use_case.execute("demo", seeds=SEEDS, gretel=first[:2])
    assert (summary.gretel, summary.gretel_removed) == (2, 3)
    demo = await env.vectors.list_ids("demo", KnowledgeKind.SQL_EXAMPLE)
    assert sorted(i for i in demo if i.startswith("gretel:")) == ["gretel:demo:1", "gretel:demo:2"]
    assert len(demo) == 4  # the two hand-written examples stay
    assert len(await env.vectors.list_ids("acme", KnowledgeKind.SQL_EXAMPLE)) == 5


async def test_without_a_pattern_selection_the_indexed_patterns_stay() -> None:
    env = Env()
    await env.use_case.execute("demo", gretel=patterns())
    summary = await env.use_case.execute("demo", seeds=SEEDS)  # --no-gretel
    assert (summary.gretel, summary.gretel_removed) == (0, 0)
    assert gretel_vector_id("demo", 1) in env.vectors.records


async def test_embeddings_are_batched() -> None:
    env = Env(batch_size=3)
    await env.use_case.execute("demo", seeds=SEEDS, gretel=patterns() * 2)
    assert env.embedder.calls == 2  # 6 texts in batches of 3


async def test_duplicate_keys_are_refused() -> None:
    with pytest.raises(ValidationFailed, match="unique keys"):
        await Env().use_case.execute("demo", seeds=[SEEDS[0], SEEDS[0]])


async def test_nothing_to_do_writes_nothing() -> None:
    env = Env()
    summary = await env.use_case.execute("demo")
    assert summary.added == summary.gretel == 0
    assert env.embedder.calls == 0


class ShortEmbedder(FakeEmbedder):
    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return (await super().embed_documents(texts))[:-1]


async def test_a_short_embedding_batch_is_an_error() -> None:
    env = Env()
    use_case = ImportSqlExamples(
        knowledge=env.knowledge, embedder=ShortEmbedder(), vectors=env.vectors
    )
    with pytest.raises(ValidationFailed):
        await use_case.execute("demo", seeds=SEEDS)
    assert env.knowledge.examples == {}


def test_shipped_examples_have_unique_keys_and_questions() -> None:
    assert len(SHOP_EXAMPLES) == 20
    assert len({e.key for e in SHOP_EXAMPLES}) == 20
    assert len({e.question for e in SHOP_EXAMPLES}) == 20


# --------------------------------------------------------------------------- script

BACKEND = Path(__file__).resolve().parents[2]


def load_script() -> ModuleType:
    path = BACKEND / "scripts" / "load_sql_examples.py"
    spec = importlib.util.spec_from_file_location("load_sql_examples", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_script_arguments() -> None:
    script = load_script()
    args = script.parse_args(
        ["--limit", "50", "--tenant", "acme", "--domains", "Retail, logistics"]
    )
    assert (args.limit, args.tenant, args.domains) == (50, "acme", ("retail", "logistics"))
    defaults = script.parse_args([])
    assert (defaults.limit, defaults.no_gretel, defaults.force) == (100, False, False)
    for bad in (["--tenant", "Bad Tenant"], ["--limit", "0"], ["--domains", " , "]):
        with pytest.raises(SystemExit):
            script.parse_args(bad)


def test_script_downloads_into_the_hf_cache_and_lists_domains_when_none_match(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = load_script()
    monkeypatch.setenv("HF_HOME", "placeholder")  # so teardown restores the original state
    monkeypatch.delenv("HF_HOME")
    monkeypatch.setattr(script, "get_settings", lambda: SimpleNamespace(hf_home=tmp_path))
    monkeypatch.setattr(script, "configure_logging", lambda *a, **k: None)
    seen: dict[str, str | None] = {}

    def read_split(name: str, split: str, *, if_missing: str) -> Iterator[dict[str, Any]]:
        seen["HF_HOME"] = os.environ.get("HF_HOME")
        yield from [row(domain="healthcare"), row(id=2, domain="space")]

    monkeypatch.setattr(script, "read_split", read_split)

    assert script.main([]) == 1
    assert seen == {"HF_HOME": str(tmp_path)}
    assert "healthcare\n  space" in capsys.readouterr().out


def test_script_keeps_the_wanted_domains_and_lists_all(monkeypatch: pytest.MonkeyPatch) -> None:
    script = load_script()
    rows = [row(id=1, domain=" Retail "), row(id=2, domain="space"), row(id=3, domain="retail")]
    hints: list[str] = []

    def read_split(name: str, split: str, *, if_missing: str) -> Iterator[dict[str, Any]]:
        hints.append(if_missing)
        yield from rows

    monkeypatch.setattr(script, "read_split", read_split)

    kept, domains = script.load_rows("gretelai/synthetic_text_to_sql", domains=["retail"])

    assert [r["id"] for r in kept] == [1, 3]
    assert domains == [" Retail ", "retail", "space"]
    assert hints[0].endswith("(or use --no-gretel)")
