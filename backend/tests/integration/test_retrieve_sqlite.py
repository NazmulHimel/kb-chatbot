"""Retrieval over the real stores: SQL chunk rows, sqlite-vec KNN and FTS5 BM25."""

from dataclasses import replace

from kbbot.application.ingestion.ingest_document import IngestRequest
from kbbot.application.retrieval.verified import verified_answer_record
from kbbot.application.tenants.ensure_tenant import EnsureTenant
from kbbot.core.config import Settings
from kbbot.core.container import Container, build_container
from kbbot.domain.models import KnowledgeKind, ReviewStatus, Source, SourceType, VerifiedAnswer
from tests.fakes import FakeEmbedder

PAGES = {
    "refunds": "# Refunds\n\nRefunds reach your bKash wallet or card within 7 working days.",
    "shipping": "# Shipping\n\nWe deliver to all 64 districts. Dhaka orders arrive in 2 days.",
    "payments": "# Payments\n\nPay with bKash, Nagad, card or cash on delivery.",
}


async def ingest(container: Container, tenant: str, name: str, markdown: str) -> str:
    await EnsureTenant(container.tenants).execute(tenant, tenant)
    source = Source(tenant_id=tenant, type=SourceType.UPLOAD, name=f"{name}.md")
    await container.documents.save_source(source)
    result = await container.ingest_document.execute(
        IngestRequest(
            tenant_id=tenant,
            source_id=source.id,
            uri=f"https://shop.example/{name}",
            filename=f"{name}.md",
            data=markdown.encode(),
            title=name.title(),
        )
    )
    return result.document.id


async def test_hybrid_retrieval_over_sqlite(migrated_settings: Settings) -> None:
    container = await build_container(migrated_settings)
    container.embedder = FakeEmbedder(dimension=migrated_settings.vector.dim)
    try:
        ids = {name: await ingest(container, "demo", name, md) for name, md in PAGES.items()}
        await ingest(container, "acme", "refunds", "# Refunds\n\nAcme refunds take 30 days.")
        retrieve = container.retrieve

        results = await retrieve.execute("demo", "When do refunds reach my card?")
        assert results[0].document_id == ids["refunds"]
        assert results[0].title == "Refunds"
        assert results[0].uri == "https://shop.example/refunds"
        assert "7 working days" in results[0].text
        assert all("Acme" not in r.text for r in results)

        # Keyword-only match (BM25) still surfaces through fusion.
        nagad = await retrieve.execute("demo", "Nagad")
        assert nagad[0].document_id == ids["payments"]

        # A deleted document's chunks never come back.
        await container.delete_document.execute("demo", ids["refunds"])
        after = await retrieve.execute("demo", "When do refunds reach my card?")
        assert ids["refunds"] not in {r.document_id for r in after}

        # Verified answers short-circuit through the real stores too, once approved.
        answer = VerifiedAnswer(
            tenant_id="demo", question="Do you deliver to Sylhet?", answer="Yes, in 3 days."
        )
        await container.knowledge.save_verified_answer(answer)  # pending
        vector = await container.embedder.embed_query(answer.question)
        await container.vector_store.upsert([verified_answer_record(answer, vector)])
        pending = await retrieve.execute("demo", "Do you deliver to Sylhet?")
        assert answer.id not in {r.id for r in pending}

        await container.knowledge.save_verified_answer(
            replace(answer, status=ReviewStatus.APPROVED)
        )
        verified = await retrieve.execute("demo", "Do you deliver to Sylhet?")
        assert verified[0].id == answer.id
        assert verified[0].from_verified
        assert verified[0].kind is KnowledgeKind.VERIFIED_ANSWER
    finally:
        await container.aclose()
