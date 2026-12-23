"""Ports: the interfaces the application layer depends on (typing.Protocol)."""

from kbbot.domain.ports.embedding import EmbedderPort, RerankerPort
from kbbot.domain.ports.llm import LLMPort, StructuredT
from kbbot.domain.ports.repositories import (
    ConversationRepository,
    DocumentRepository,
    FeedbackRepository,
    IngestionJobRepository,
    InsightsRepository,
    KnowledgeRepository,
    RefreshTokenRepository,
    SchemaAnnotationRepository,
    TenantRepository,
    UserRepository,
    WidgetKeyRepository,
)
from kbbot.domain.ports.services import (
    AccessTokenPort,
    ChunkerPort,
    ClockPort,
    FileStorePort,
    JobHandler,
    JobQueuePort,
    ParserPort,
    PasswordHasherPort,
    RateLimiterPort,
    ShopDatabasePort,
    WebFetcherPort,
)
from kbbot.domain.ports.vector_store import VectorStorePort

__all__ = [
    "AccessTokenPort",
    "ChunkerPort",
    "ClockPort",
    "ConversationRepository",
    "DocumentRepository",
    "EmbedderPort",
    "FeedbackRepository",
    "FileStorePort",
    "IngestionJobRepository",
    "InsightsRepository",
    "JobHandler",
    "JobQueuePort",
    "KnowledgeRepository",
    "LLMPort",
    "ParserPort",
    "PasswordHasherPort",
    "RateLimiterPort",
    "RefreshTokenRepository",
    "RerankerPort",
    "SchemaAnnotationRepository",
    "ShopDatabasePort",
    "StructuredT",
    "TenantRepository",
    "UserRepository",
    "VectorStorePort",
    "WebFetcherPort",
    "WidgetKeyRepository",
]
