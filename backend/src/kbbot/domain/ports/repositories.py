"""Persistence ports for the application database."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from kbbot.domain.models import (
    ChatStats,
    Chunk,
    Conversation,
    ConversationFilter,
    ConversationOverview,
    Document,
    Feedback,
    IngestionJob,
    Message,
    Rating,
    RefreshToken,
    ReviewStatus,
    SchemaAnnotation,
    Source,
    SourceStatus,
    SQLExample,
    Tenant,
    User,
    UserRole,
    VerifiedAnswer,
    WidgetKey,
)


class TenantRepository(Protocol):
    """Tenants."""

    async def add(self, tenant: Tenant) -> None:
        """Store a new tenant."""
        ...

    async def get(self, tenant_id: str) -> Tenant | None:
        """Return a tenant or None."""
        ...

    async def list_all(self) -> list[Tenant]:
        """Every tenant, by id."""
        ...


class DocumentRepository(Protocol):
    """Sources, documents and chunks."""

    async def save_source(self, source: Source) -> None:
        """Insert or update a source."""
        ...

    async def get_source(self, tenant_id: str, source_id: str) -> Source | None:
        """Return a source of the tenant or None."""
        ...

    async def list_sources(self, tenant_id: str) -> list[Source]:
        """All sources of a tenant."""
        ...

    async def set_source_status(self, tenant_id: str, source_id: str, status: SourceStatus) -> None:
        """Change only the status (and ``updated_at``); nothing if the source is gone, so a
        job that is still running cannot bring back a deleted source."""
        ...

    async def delete_source(self, tenant_id: str, source_id: str) -> bool:
        """Delete a source with its documents and their chunks; True if it existed."""
        ...

    async def save_document(self, document: Document) -> None:
        """Insert or update a document."""
        ...

    async def get_document(self, tenant_id: str, document_id: str) -> Document | None:
        """Return a document of the tenant or None."""
        ...

    async def get_document_by_uri(self, tenant_id: str, uri: str) -> Document | None:
        """Find a document by its uri (used for content-hash re-sync)."""
        ...

    async def list_documents(
        self, tenant_id: str, *, source_id: str | None = None
    ) -> list[Document]:
        """Documents of a tenant, optionally of one source."""
        ...

    async def delete_document(self, tenant_id: str, document_id: str) -> bool:
        """Delete a document and its chunks; True if it existed."""
        ...

    async def replace_chunks(
        self, tenant_id: str, document_id: str, chunks: Sequence[Chunk]
    ) -> None:
        """Replace all chunks of a document."""
        ...

    async def save_document_with_chunks(self, document: Document, chunks: Sequence[Chunk]) -> None:
        """Insert or update a document and replace its chunks in one transaction."""
        ...

    async def list_chunks(self, tenant_id: str, document_id: str) -> list[Chunk]:
        """Chunks of a document in position order."""
        ...

    async def get_chunks(self, tenant_id: str, chunk_ids: Sequence[str]) -> list[Chunk]:
        """Chunks by id (unknown ids are skipped)."""
        ...

    async def chunk_counts(self, tenant_id: str) -> dict[str, int]:
        """Number of chunks per document id (documents without chunks are left out)."""
        ...


class IngestionJobRepository(Protocol):
    """Background ingestion jobs."""

    async def save(self, job: IngestionJob) -> None:
        """Insert or update a job."""
        ...

    async def get(self, tenant_id: str, job_id: str) -> IngestionJob | None:
        """Return a job or None."""
        ...

    async def list_recent(self, tenant_id: str, *, limit: int = 50) -> list[IngestionJob]:
        """The tenant's newest jobs first."""
        ...

    async def list_unfinished(self) -> list[IngestionJob]:
        """Queued or running jobs of every tenant (to fail them after a restart)."""
        ...


class ConversationRepository(Protocol):
    """Conversations and messages."""

    async def save_conversation(self, conversation: Conversation) -> None:
        """Insert or update a conversation."""
        ...

    async def get_conversation(self, tenant_id: str, conversation_id: str) -> Conversation | None:
        """Return a conversation or None."""
        ...

    async def list_conversations(
        self,
        tenant_id: str,
        user_id: str,
        *,
        limit: int,
        before: tuple[datetime, str] | None = None,
    ) -> list[Conversation]:
        """The user's conversations, most recently used first. ``before`` continues a list:
        the ``updated_at`` and id of its last conversation."""
        ...

    async def add_message(self, message: Message) -> None:
        """Append a message."""
        ...

    async def get_message(self, tenant_id: str, message_id: str) -> Message | None:
        """Return a message or None."""
        ...

    async def list_messages(
        self, tenant_id: str, conversation_id: str, *, limit: int | None = None
    ) -> list[Message]:
        """Messages oldest first; with ``limit`` only the most recent ones."""
        ...

    async def get_messages(self, tenant_id: str, message_ids: Sequence[str]) -> list[Message]:
        """Messages of the tenant by id, from any conversation (unknown ids are skipped)."""
        ...

    async def list_unanswered(self, tenant_id: str, since: datetime) -> list[Message]:
        """Answers saved as ``answered: false`` since then, from every conversation, oldest
        first; without refusals (``blocked``) and answers that broke off (``error``)."""
        ...


class FeedbackRepository(Protocol):
    """User feedback on assistant messages."""

    async def save(self, feedback: Feedback) -> None:
        """Store feedback in place of the user's earlier feedback on the same message.

        Feedback without a user id counts as one (anonymous) user per message.
        """
        ...

    async def list_for_message(self, tenant_id: str, message_id: str) -> list[Feedback]:
        """All feedback on a message."""
        ...

    async def list_for_messages(self, tenant_id: str, message_ids: Sequence[str]) -> list[Feedback]:
        """All feedback on these messages, oldest first."""
        ...

    async def ratings_by(
        self, tenant_id: str, user_id: str | None, message_ids: Sequence[str]
    ) -> dict[str, Rating]:
        """How this user (None: the anonymous one) rated these messages, by message id."""
        ...

    async def list_for_knowledge(self, tenant_id: str, knowledge_id: str) -> list[Feedback]:
        """All feedback that counts for a learned item, oldest first."""
        ...

    async def list_since(
        self, tenant_id: str, since: datetime, *, rating: Rating
    ) -> list[Feedback]:
        """The tenant's feedback with this rating given since then, oldest first."""
        ...


class InsightsRepository(Protocol):
    """What admins read about all conversations of a tenant."""

    async def search_conversations(
        self,
        tenant_id: str,
        wanted: ConversationFilter,
        *,
        limit: int,
        before: tuple[datetime, str] | None = None,
    ) -> list[ConversationOverview]:
        """Every user's conversations that fit, most recently used first. ``before`` continues
        a list: the ``updated_at`` and id of its last conversation."""
        ...

    async def chat_stats(self, tenant_id: str, since: datetime) -> ChatStats:
        """Questions asked, answers and votes given since then. Step times cover complete
        answers only: neither refused nor broken off."""
        ...


class KnowledgeRepository(Protocol):
    """Learned knowledge: verified answers and SQL examples."""

    async def save_verified_answer(self, answer: VerifiedAnswer) -> None:
        """Insert or update a verified answer."""
        ...

    async def get_verified_answer(self, tenant_id: str, answer_id: str) -> VerifiedAnswer | None:
        """Return a verified answer or None."""
        ...

    async def list_verified_answers(
        self, tenant_id: str, *, status: ReviewStatus | None = None
    ) -> list[VerifiedAnswer]:
        """Verified answers, optionally filtered by status."""
        ...

    async def get_verified_answers(
        self, tenant_id: str, answer_ids: Sequence[str]
    ) -> list[VerifiedAnswer]:
        """Verified answers of the tenant by id, any status (unknown ids are skipped)."""
        ...

    async def save_sql_example(self, example: SQLExample) -> None:
        """Insert or update an SQL example."""
        ...

    async def get_sql_example(self, tenant_id: str, example_id: str) -> SQLExample | None:
        """Return an SQL example or None."""
        ...

    async def list_sql_examples(
        self, tenant_id: str, *, status: ReviewStatus | None = None
    ) -> list[SQLExample]:
        """SQL examples, optionally filtered by status."""
        ...

    async def get_sql_examples(
        self, tenant_id: str, example_ids: Sequence[str]
    ) -> list[SQLExample]:
        """SQL examples of the tenant by id, any status (unknown ids are skipped)."""
        ...


class SchemaAnnotationRepository(Protocol):
    """Admin descriptions of shop tables and columns, per tenant."""

    async def list_annotations(
        self, tenant_id: str, *, table_name: str | None = None
    ) -> list[SchemaAnnotation]:
        """The tenant's annotations, optionally of one table."""
        ...

    async def replace_table_annotations(
        self, tenant_id: str, table_name: str, annotations: Sequence[SchemaAnnotation]
    ) -> None:
        """Make ``annotations`` the table's only annotations, in one transaction."""
        ...


class UserRepository(Protocol):
    """Logins. The e-mail address is unique across tenants."""

    async def add(self, user: User) -> None:
        """Store a new user; ``Conflict`` if the e-mail address is taken."""
        ...

    async def get(self, tenant_id: str, user_id: str) -> User | None:
        """A user of the tenant, or None."""
        ...

    async def get_by_email(self, email: str) -> User | None:
        """The user with this normalised e-mail in any tenant: a login does not know the tenant.

        The only lookup that does not filter by tenant.
        """
        ...

    async def save(self, user: User) -> None:
        """Replace a stored user (role, active, password hash); ``NotFound`` if it is gone."""
        ...

    async def count(self, tenant_id: str, *, role: UserRole | None = None) -> int:
        """How many users the tenant has, optionally of one role."""
        ...


class RefreshTokenRepository(Protocol):
    """Refresh tokens by hash. A token alone identifies its login, so lookups need no tenant."""

    async def add(self, token: RefreshToken) -> None:
        """Store a new token."""
        ...

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        """The token with this hash, or None."""
        ...

    async def use(self, token_id: str, now: datetime) -> bool:
        """Mark the token used, only if it is neither used nor revoked: True if this call did.

        One atomic step, so of two requests with the same token only one succeeds.
        """
        ...

    async def revoke_family(self, family_id: str, now: datetime) -> int:
        """Revoke every token of one login; returns how many were still open."""
        ...

    async def revoke_user(self, tenant_id: str, user_id: str, now: datetime) -> int:
        """Revoke every token of a user (all their logins)."""
        ...

    async def delete_expired(self, now: datetime) -> int:
        """Remove tokens past their expiry; a used token is kept until then (reuse check)."""
        ...


class WidgetKeyRepository(Protocol):
    """Widget keys of each tenant."""

    async def add(self, key: WidgetKey) -> None:
        """Store a new key."""
        ...

    async def get(self, tenant_id: str, key_id: str) -> WidgetKey | None:
        """A key of the tenant, or None."""
        ...

    async def get_by_public_key(self, public_key: str) -> WidgetKey | None:
        """The key with this public key in any tenant: the embedding page does not know the
        tenant. The only lookup that does not filter by tenant."""
        ...

    async def list(self, tenant_id: str) -> list[WidgetKey]:
        """The tenant's keys, newest first."""
        ...

    async def save(self, key: WidgetKey) -> None:
        """Replace a stored key; ``NotFound`` if it is gone."""
        ...
