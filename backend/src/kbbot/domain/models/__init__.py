"""Domain entities and value objects (pure Python, no framework imports)."""

from kbbot.domain.models.auth import Principal, RefreshToken
from kbbot.domain.models.common import KnowledgeKind, Metadata, ReviewStatus, freeze, utcnow
from kbbot.domain.models.conversation import (
    STOPPED,
    AnswerOutcome,
    Citation,
    Conversation,
    Message,
    Role,
)
from kbbot.domain.models.document import Chunk, Document, RetrievedChunk
from kbbot.domain.models.insights import (
    ChatStats,
    ConversationFilter,
    ConversationOverview,
    StepTime,
)
from kbbot.domain.models.learning import Feedback, Rating, SQLExample, VerifiedAnswer
from kbbot.domain.models.llm import LLMMessage, LLMResult, LLMRole, TokenUsage, UsageCollector
from kbbot.domain.models.parsing import FetchedResource, ParsedDocument, TextChunk
from kbbot.domain.models.routing import Language, Route, RouteDecision
from kbbot.domain.models.source import (
    IngestionJob,
    JobCounts,
    JobStatus,
    Source,
    SourceStatus,
    SourceType,
)
from kbbot.domain.models.sql import (
    ColumnSchema,
    SchemaAnnotation,
    SQLQuery,
    SQLResult,
    TableSchema,
)
from kbbot.domain.models.tenant import Tenant
from kbbot.domain.models.user import User, UserRole, check_password, normalize_email
from kbbot.domain.models.vector import VectorHit, VectorRecord
from kbbot.domain.models.widget import WidgetKey, normalize_origin

__all__ = [
    "STOPPED",
    "AnswerOutcome",
    "ChatStats",
    "Chunk",
    "Citation",
    "ColumnSchema",
    "Conversation",
    "ConversationFilter",
    "ConversationOverview",
    "Document",
    "Feedback",
    "FetchedResource",
    "IngestionJob",
    "JobCounts",
    "JobStatus",
    "KnowledgeKind",
    "LLMMessage",
    "LLMResult",
    "LLMRole",
    "Language",
    "Message",
    "Metadata",
    "ParsedDocument",
    "Principal",
    "Rating",
    "RefreshToken",
    "RetrievedChunk",
    "ReviewStatus",
    "Role",
    "Route",
    "RouteDecision",
    "SQLExample",
    "SQLQuery",
    "SQLResult",
    "SchemaAnnotation",
    "Source",
    "SourceStatus",
    "SourceType",
    "StepTime",
    "TableSchema",
    "Tenant",
    "TextChunk",
    "TokenUsage",
    "UsageCollector",
    "User",
    "UserRole",
    "VectorHit",
    "VectorRecord",
    "VerifiedAnswer",
    "WidgetKey",
    "check_password",
    "freeze",
    "normalize_email",
    "normalize_origin",
    "utcnow",
]
