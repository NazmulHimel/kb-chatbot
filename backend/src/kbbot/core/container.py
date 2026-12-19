"""Dependency-injection container: the only place that knows concrete adapters."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncEngine

from kbbot.application.ingestion.chunker import StructureAwareChunker
from kbbot.application.ingestion.delete_document import DeleteDocument
from kbbot.application.ingestion.ingest_document import IngestDocument
from kbbot.core.config import BACKEND_DIR, Settings
from kbbot.domain.ports import (
    ChunkerPort,
    ConversationRepository,
    DocumentRepository,
    EmbedderPort,
    FeedbackRepository,
    IngestionJobRepository,
    KnowledgeRepository,
    LLMPort,
    ParserPort,
    RerankerPort,
    TenantRepository,
)
from kbbot.infrastructure.db.engine import create_engine, create_session_factory, ping
from kbbot.infrastructure.db.migrations import current_revision, head_revision
from kbbot.infrastructure.db.repositories import (
    SqlConversationRepository,
    SqlDocumentRepository,
    SqlFeedbackRepository,
    SqlIngestionJobRepository,
    SqlKnowledgeRepository,
    SqlTenantRepository,
)
from kbbot.infrastructure.embedding.bge_m3 import BgeM3Embedder
from kbbot.infrastructure.llm.fallback import FallbackLLM
from kbbot.infrastructure.llm.openai_compatible import OpenAICompatibleLLM
from kbbot.infrastructure.parsing.csv_parser import CsvParser
from kbbot.infrastructure.parsing.docling_parser import DoclingParser, docling_available
from kbbot.infrastructure.parsing.docx_parser import DocxParser
from kbbot.infrastructure.parsing.fallback import FallbackParser
from kbbot.infrastructure.parsing.html_parser import HtmlParser
from kbbot.infrastructure.parsing.markdown_parser import MarkdownParser
from kbbot.infrastructure.parsing.pdf_parser import PypdfParser
from kbbot.infrastructure.parsing.registry import ParserRegistry
from kbbot.infrastructure.parsing.text_parser import TextParser
from kbbot.infrastructure.rerank.bge_reranker import BgeReranker, NoOpReranker
from kbbot.infrastructure.vector.sqlite_vec_store import SqliteVecStore

ALEMBIC_DIR = BACKEND_DIR / "alembic"

DbStatus = Literal["ok", "outdated", "error"]


@dataclass(slots=True, kw_only=True)
class Container:
    """Holds process-wide singletons. Built once in the FastAPI lifespan."""

    settings: Settings
    app_db_engine: AsyncEngine
    vector_store: SqliteVecStore
    tenants: TenantRepository
    documents: DocumentRepository
    jobs: IngestionJobRepository
    conversations: ConversationRepository
    feedback: FeedbackRepository
    knowledge: KnowledgeRepository
    llm: LLMPort
    embedder: EmbedderPort
    reranker: RerankerPort
    parser: ParserPort
    chunker: ChunkerPort
    migration_head: str | None = None

    async def app_db_ok(self) -> bool:
        """Health probe for the application database."""
        return await ping(self.app_db_engine)

    async def app_db_status(self) -> DbStatus:
        """``ok``, ``outdated`` (migrations missing) or ``error`` (unreachable)."""
        if not await self.app_db_ok():
            return "error"
        if self.migration_head is None:
            return "ok"
        current = await current_revision(self.app_db_engine)
        return "ok" if current == self.migration_head else "outdated"

    # Use cases are cheap and stateless: built on access from the current ports, so tests can
    # swap a port (e.g. a fake embedder) after the container is built.

    @property
    def ingest_document(self) -> IngestDocument:
        """Parse, chunk, embed and index one document."""
        return IngestDocument(
            parser=self.parser,
            chunker=self.chunker,
            embedder=self.embedder,
            vectors=self.vector_store,
            documents=self.documents,
            embed_batch_size=self.settings.embedding.batch_size,
        )

    @property
    def delete_document(self) -> DeleteDocument:
        """Delete a document with its chunks and vectors."""
        return DeleteDocument(documents=self.documents, vectors=self.vector_store)

    async def aclose(self) -> None:
        """Release resources held by the singletons."""
        await self.vector_store.close()
        await self.app_db_engine.dispose()


def build_llm(settings: Settings) -> LLMPort:
    """Primary OpenAI-compatible model, wrapped with an Ollama fallback when enabled."""
    llm = settings.llm
    api_key = llm.api_key.get_secret_value() if llm.api_key else None
    primary = OpenAICompatibleLLM(
        provider=llm.provider,
        model=llm.model,
        base_url=llm.base_url,
        api_key=api_key,
        timeout=llm.timeout,
        max_retries=llm.max_retries,
        temperature=llm.temperature,
    )
    if not llm.fallback_enabled:
        return primary
    secondary = OpenAICompatibleLLM(
        provider="ollama",
        model=llm.fallback_model,
        base_url=llm.fallback_base_url,
        api_key=None,
        timeout=llm.timeout,
        max_retries=1,
        temperature=llm.temperature,
    )
    return FallbackLLM(primary, secondary)


def build_reranker(settings: Settings) -> RerankerPort:
    """bge-reranker when the feature flag is on, otherwise a pass-through."""
    if not settings.rag.use_reranker:
        return NoOpReranker()
    return BgeReranker(
        model_name=settings.rag.reranker_model,
        device=settings.embedding.device,
        cache_dir=settings.hf_home,
        batch_size=settings.embedding.batch_size,
    )


def build_parser(settings: Settings, *, docling_installed: bool | None = None) -> ParserPort:
    """All file parsers behind one registry; docling first for PDF/DOCX when installed."""
    installed = docling_available() if docling_installed is None else docling_installed
    pdf: ParserPort = PypdfParser()
    docx: ParserPort = DocxParser()
    if settings.ingestion.use_docling and installed:
        docling = DoclingParser()
        pdf = FallbackParser(docling, pdf)
        docx = FallbackParser(docling, docx)
    return ParserRegistry([pdf, docx, HtmlParser(), MarkdownParser(), TextParser(), CsvParser()])


async def build_container(settings: Settings) -> Container:
    """Wire concrete adapters from ``settings``. Models load lazily on first use."""
    # Hugging Face libraries read HF_HOME; keep model downloads where settings say.
    os.environ.setdefault("HF_HOME", str(settings.hf_home))
    engine = create_engine(settings.db.app_db_url, echo=settings.db.echo)
    sessions = create_session_factory(engine)
    vector_store = SqliteVecStore(settings.vector.sqlite_path, settings.vector.dim)
    await vector_store.initialize()
    return Container(
        settings=settings,
        app_db_engine=engine,
        vector_store=vector_store,
        tenants=SqlTenantRepository(sessions),
        documents=SqlDocumentRepository(sessions),
        jobs=SqlIngestionJobRepository(sessions),
        conversations=SqlConversationRepository(sessions),
        feedback=SqlFeedbackRepository(sessions),
        knowledge=SqlKnowledgeRepository(sessions),
        llm=build_llm(settings),
        embedder=BgeM3Embedder(
            model_name=settings.embedding.model_name,
            dimension=settings.vector.dim,
            device=settings.embedding.device,
            batch_size=settings.embedding.batch_size,
            cache_dir=settings.hf_home,
            query_cache_size=settings.embedding.query_cache_size,
        ),
        reranker=build_reranker(settings),
        parser=build_parser(settings),
        chunker=StructureAwareChunker(
            chunk_size=settings.rag.chunk_size, chunk_overlap=settings.rag.chunk_overlap
        ),
        migration_head=head_revision(ALEMBIC_DIR),
    )
