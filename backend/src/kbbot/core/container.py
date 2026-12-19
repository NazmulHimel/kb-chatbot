"""Dependency-injection container: the only place that knows concrete adapters."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from kbbot.core.config import Settings
from kbbot.domain.ports import (
    ConversationRepository,
    DocumentRepository,
    FeedbackRepository,
    IngestionJobRepository,
    KnowledgeRepository,
    TenantRepository,
)
from kbbot.infrastructure.db.engine import create_engine, create_session_factory, ping
from kbbot.infrastructure.db.repositories import (
    SqlConversationRepository,
    SqlDocumentRepository,
    SqlFeedbackRepository,
    SqlIngestionJobRepository,
    SqlKnowledgeRepository,
    SqlTenantRepository,
)
from kbbot.infrastructure.vector.sqlite_vec_store import SqliteVecStore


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

    async def app_db_ok(self) -> bool:
        """Health probe for the application database."""
        return await ping(self.app_db_engine)

    async def aclose(self) -> None:
        """Release resources held by the singletons."""
        await self.vector_store.close()
        await self.app_db_engine.dispose()


async def build_container(settings: Settings) -> Container:
    """Wire concrete adapters from ``settings``."""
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
    )
