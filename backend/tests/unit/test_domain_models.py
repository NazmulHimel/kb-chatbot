from dataclasses import FrozenInstanceError

import pytest

from kbbot.core.errors import ValidationFailed
from kbbot.domain.models import (
    Chunk,
    Citation,
    Document,
    IngestionJob,
    JobStatus,
    KnowledgeKind,
    Source,
    SourceType,
    SQLExample,
    SQLResult,
    Tenant,
    TokenUsage,
    VectorRecord,
    VerifiedAnswer,
    freeze,
)


def test_entities_are_frozen() -> None:
    tenant = Tenant(name="Demo shop")
    with pytest.raises(FrozenInstanceError):
        tenant.name = "Other"  # type: ignore[misc]


def test_metadata_is_read_only() -> None:
    chunk = Chunk(
        tenant_id="t", document_id="d", text="hello", position=0, metadata=freeze({"a": 1})
    )
    with pytest.raises(TypeError):
        chunk.metadata["a"] = 2  # type: ignore[index]


def test_entities_get_time_ordered_ids() -> None:
    first, second = Tenant(name="a"), Tenant(name="b")
    assert first.id < second.id
    assert first.created_at.tzinfo is not None


@pytest.mark.parametrize(
    "factory",
    [
        lambda: Tenant(name="  "),
        lambda: Source(tenant_id="t", type=SourceType.URL, name="site"),
        lambda: Document(tenant_id="t", source_id="s", title="x", uri="u", content_hash=""),
        lambda: Chunk(tenant_id="t", document_id="d", text="x", position=-1),
        lambda: Chunk(tenant_id="t", document_id="d", text="   ", position=0),
        lambda: Citation(index=0, title="x"),
        lambda: VerifiedAnswer(tenant_id="t", question="q", answer=""),
        lambda: SQLExample(tenant_id="t", question="", sql="SELECT 1"),
        lambda: SQLResult(columns=("a", "b"), rows=((1,),)),
        lambda: VectorRecord(
            id="1", tenant_id="t", kind=KnowledgeKind.CHUNK, text="x", embedding=()
        ),
    ],
)
def test_invariants_are_enforced(factory: object) -> None:
    with pytest.raises(ValidationFailed):
        factory()  # type: ignore[operator]


def test_sql_result_row_count() -> None:
    result = SQLResult(columns=("id",), rows=((1,), (2,)), truncated=True)
    assert result.row_count == 2


def test_job_finished_flag() -> None:
    job = IngestionJob(tenant_id="t", kind="ingest_file")
    assert not job.finished
    assert job.status is JobStatus.QUEUED
    from dataclasses import replace

    assert replace(job, status=JobStatus.FAILED).finished


def test_token_usage_total() -> None:
    assert TokenUsage(prompt_tokens=10, completion_tokens=5).total_tokens == 15
