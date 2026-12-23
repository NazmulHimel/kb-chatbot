"""SQLAlchemy implementations of the repository ports.

Each public method runs in its own transaction. Every query filters by ``tenant_id``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import TypeAlias

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from kbbot.core.errors import Conflict, NotFound
from kbbot.domain.models import (
    Chunk,
    Conversation,
    Document,
    Feedback,
    IngestionJob,
    JobStatus,
    Message,
    Rating,
    RefreshToken,
    ReviewStatus,
    Role,
    SchemaAnnotation,
    Source,
    SourceStatus,
    SQLExample,
    Tenant,
    User,
    UserRole,
    VerifiedAnswer,
    WidgetKey,
    utcnow,
)
from kbbot.infrastructure.db import mappers
from kbbot.infrastructure.db.models import (
    ChunkRow,
    ConversationRow,
    DocumentRow,
    FeedbackRow,
    IngestionJobRow,
    MessageRow,
    RefreshTokenRow,
    SchemaAnnotationRow,
    SourceRow,
    SQLExampleRow,
    TenantRow,
    UserRow,
    VerifiedAnswerRow,
    WidgetKeyRow,
)

SessionFactory: TypeAlias = async_sessionmaker[AsyncSession]


class SqlTenantRepository:
    """Tenants table."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(self, tenant: Tenant) -> None:
        async with self._sessions.begin() as session:
            session.add(mappers.tenant_to_row(tenant))

    async def get(self, tenant_id: str) -> Tenant | None:
        async with self._sessions() as session:
            row = await session.get(TenantRow, tenant_id)
            return mappers.tenant_from_row(row) if row else None

    async def list_all(self) -> list[Tenant]:
        async with self._sessions() as session:
            rows = await session.scalars(select(TenantRow).order_by(TenantRow.id))
            return [mappers.tenant_from_row(r) for r in rows]


class SqlDocumentRepository:
    """Sources, documents and chunks tables."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save_source(self, source: Source) -> None:
        async with self._sessions.begin() as session:
            await session.merge(mappers.source_to_row(source))

    async def get_source(self, tenant_id: str, source_id: str) -> Source | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(SourceRow).where(SourceRow.tenant_id == tenant_id, SourceRow.id == source_id)
            )
            return mappers.source_from_row(row) if row else None

    async def list_sources(self, tenant_id: str) -> list[Source]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(SourceRow).where(SourceRow.tenant_id == tenant_id).order_by(SourceRow.id)
            )
            return [mappers.source_from_row(r) for r in rows]

    async def set_source_status(self, tenant_id: str, source_id: str, status: SourceStatus) -> None:
        async with self._sessions.begin() as session:
            await session.execute(
                update(SourceRow)
                .where(SourceRow.tenant_id == tenant_id, SourceRow.id == source_id)
                .values(status=status.value, updated_at=utcnow())
            )

    async def delete_source(self, tenant_id: str, source_id: str) -> bool:
        async with self._sessions.begin() as session:  # the foreign keys delete the rest
            result = await session.execute(
                delete(SourceRow).where(SourceRow.tenant_id == tenant_id, SourceRow.id == source_id)
            )
            return bool(getattr(result, "rowcount", 0))

    async def save_document(self, document: Document) -> None:
        async with self._sessions.begin() as session:
            await session.merge(mappers.document_to_row(document))

    async def get_document(self, tenant_id: str, document_id: str) -> Document | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(DocumentRow).where(
                    DocumentRow.tenant_id == tenant_id, DocumentRow.id == document_id
                )
            )
            return mappers.document_from_row(row) if row else None

    async def get_document_by_uri(self, tenant_id: str, uri: str) -> Document | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(DocumentRow)
                .where(DocumentRow.tenant_id == tenant_id, DocumentRow.uri == uri)
                .limit(1)
            )
            return mappers.document_from_row(row) if row else None

    async def list_documents(
        self, tenant_id: str, *, source_id: str | None = None
    ) -> list[Document]:
        query = select(DocumentRow).where(DocumentRow.tenant_id == tenant_id)
        if source_id is not None:
            query = query.where(DocumentRow.source_id == source_id)
        async with self._sessions() as session:
            rows = await session.scalars(query.order_by(DocumentRow.id))
            return [mappers.document_from_row(r) for r in rows]

    async def delete_document(self, tenant_id: str, document_id: str) -> bool:
        async with self._sessions.begin() as session:
            await session.execute(
                delete(ChunkRow).where(
                    ChunkRow.tenant_id == tenant_id, ChunkRow.document_id == document_id
                )
            )
            result = await session.execute(
                delete(DocumentRow).where(
                    DocumentRow.tenant_id == tenant_id, DocumentRow.id == document_id
                )
            )
            return bool(getattr(result, "rowcount", 0))

    async def replace_chunks(
        self, tenant_id: str, document_id: str, chunks: Sequence[Chunk]
    ) -> None:
        async with self._sessions.begin() as session:
            await session.execute(
                delete(ChunkRow).where(
                    ChunkRow.tenant_id == tenant_id, ChunkRow.document_id == document_id
                )
            )
            session.add_all(mappers.chunk_to_row(c) for c in chunks)

    async def save_document_with_chunks(self, document: Document, chunks: Sequence[Chunk]) -> None:
        async with self._sessions.begin() as session:
            await session.merge(mappers.document_to_row(document))
            # Chunks reference the document (FK). Autoflush before the DELETE below would also
            # write it first; flushing explicitly keeps that order from depending on it.
            await session.flush()
            await session.execute(
                delete(ChunkRow).where(
                    ChunkRow.tenant_id == document.tenant_id, ChunkRow.document_id == document.id
                )
            )
            session.add_all(mappers.chunk_to_row(c) for c in chunks)

    async def list_chunks(self, tenant_id: str, document_id: str) -> list[Chunk]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(ChunkRow)
                .where(ChunkRow.tenant_id == tenant_id, ChunkRow.document_id == document_id)
                .order_by(ChunkRow.position)
            )
            return [mappers.chunk_from_row(r) for r in rows]

    async def get_chunks(self, tenant_id: str, chunk_ids: Sequence[str]) -> list[Chunk]:
        if not chunk_ids:
            return []
        async with self._sessions() as session:
            rows = await session.scalars(
                select(ChunkRow).where(
                    ChunkRow.tenant_id == tenant_id, ChunkRow.id.in_(list(chunk_ids))
                )
            )
            by_id = {r.id: mappers.chunk_from_row(r) for r in rows}
        return [by_id[i] for i in chunk_ids if i in by_id]

    async def chunk_counts(self, tenant_id: str) -> dict[str, int]:
        async with self._sessions() as session:
            rows = await session.execute(
                select(ChunkRow.document_id, func.count())
                .where(ChunkRow.tenant_id == tenant_id)
                .group_by(ChunkRow.document_id)
            )
            return {document_id: int(count) for document_id, count in rows}


class SqlIngestionJobRepository:
    """Ingestion jobs table."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, job: IngestionJob) -> None:
        async with self._sessions.begin() as session:
            await session.merge(mappers.job_to_row(job))

    async def get(self, tenant_id: str, job_id: str) -> IngestionJob | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(IngestionJobRow).where(
                    IngestionJobRow.tenant_id == tenant_id, IngestionJobRow.id == job_id
                )
            )
            return mappers.job_from_row(row) if row else None

    async def list_recent(self, tenant_id: str, *, limit: int = 50) -> list[IngestionJob]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(IngestionJobRow)
                .where(IngestionJobRow.tenant_id == tenant_id)
                .order_by(IngestionJobRow.created_at.desc(), IngestionJobRow.id.desc())
                .limit(limit)
            )
            return [mappers.job_from_row(r) for r in rows]

    async def list_unfinished(self) -> list[IngestionJob]:
        unfinished = (JobStatus.QUEUED.value, JobStatus.RUNNING.value)
        async with self._sessions() as session:
            rows = await session.scalars(
                select(IngestionJobRow)
                .where(IngestionJobRow.status.in_(unfinished))
                .order_by(IngestionJobRow.created_at, IngestionJobRow.id)
            )
            return [mappers.job_from_row(r) for r in rows]


class SqlConversationRepository:
    """Conversations and messages tables."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save_conversation(self, conversation: Conversation) -> None:
        async with self._sessions.begin() as session:
            await session.merge(mappers.conversation_to_row(conversation))

    async def get_conversation(self, tenant_id: str, conversation_id: str) -> Conversation | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(ConversationRow).where(
                    ConversationRow.tenant_id == tenant_id, ConversationRow.id == conversation_id
                )
            )
            return mappers.conversation_from_row(row) if row else None

    async def list_conversations(
        self,
        tenant_id: str,
        user_id: str,
        *,
        limit: int,
        before: tuple[datetime, str] | None = None,
    ) -> list[Conversation]:
        query = select(ConversationRow).where(
            ConversationRow.tenant_id == tenant_id, ConversationRow.user_id == user_id
        )
        if before is not None:
            used_at, last_id = before
            query = query.where(
                or_(
                    ConversationRow.updated_at < used_at,
                    and_(ConversationRow.updated_at == used_at, ConversationRow.id < last_id),
                )
            )
        query = query.order_by(ConversationRow.updated_at.desc(), ConversationRow.id.desc())
        async with self._sessions() as session:
            rows = await session.scalars(query.limit(limit))
            return [mappers.conversation_from_row(r) for r in rows]

    async def add_message(self, message: Message) -> None:
        async with self._sessions.begin() as session:
            session.add(mappers.message_to_row(message))

    async def get_message(self, tenant_id: str, message_id: str) -> Message | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(MessageRow).where(
                    MessageRow.tenant_id == tenant_id, MessageRow.id == message_id
                )
            )
            return mappers.message_from_row(row) if row else None

    async def list_messages(
        self, tenant_id: str, conversation_id: str, *, limit: int | None = None
    ) -> list[Message]:
        query = (
            select(MessageRow)
            .where(MessageRow.tenant_id == tenant_id, MessageRow.conversation_id == conversation_id)
            .order_by(MessageRow.created_at.desc(), MessageRow.id.desc())
        )
        if limit is not None:
            query = query.limit(limit)
        async with self._sessions() as session:
            rows = list(await session.scalars(query))
        return [mappers.message_from_row(r) for r in reversed(rows)]

    async def get_messages(self, tenant_id: str, message_ids: Sequence[str]) -> list[Message]:
        if not message_ids:
            return []
        async with self._sessions() as session:
            rows = await session.scalars(
                select(MessageRow)
                .where(MessageRow.tenant_id == tenant_id, MessageRow.id.in_(list(message_ids)))
                .order_by(MessageRow.created_at, MessageRow.id)
            )
            return [mappers.message_from_row(r) for r in rows]

    async def list_unanswered(self, tenant_id: str, since: datetime) -> list[Message]:
        metadata = MessageRow.metadata_
        async with self._sessions() as session:
            rows = await session.scalars(
                select(MessageRow)
                .where(
                    MessageRow.tenant_id == tenant_id,
                    MessageRow.created_at >= since,
                    MessageRow.role == Role.ASSISTANT.value,
                    metadata["answered"].as_boolean().is_(False),
                    metadata["blocked"].as_string().is_(None),
                    metadata["error"].as_string().is_(None),
                )
                .order_by(MessageRow.created_at, MessageRow.id)
            )
            return [mappers.message_from_row(r) for r in rows]


class SqlFeedbackRepository:
    """Feedback table."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save(self, feedback: Feedback) -> None:
        async with self._sessions.begin() as session:
            # One transaction that starts with a write, so two clicks cannot both insert.
            await session.execute(
                delete(FeedbackRow).where(
                    FeedbackRow.tenant_id == feedback.tenant_id,
                    FeedbackRow.message_id == feedback.message_id,
                    FeedbackRow.user_id.is_not_distinct_from(feedback.user_id),
                )
            )
            session.add(mappers.feedback_to_row(feedback))

    async def list_for_message(self, tenant_id: str, message_id: str) -> list[Feedback]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(FeedbackRow)
                .where(FeedbackRow.tenant_id == tenant_id, FeedbackRow.message_id == message_id)
                .order_by(FeedbackRow.id)
            )
            return [mappers.feedback_from_row(r) for r in rows]

    async def list_for_messages(self, tenant_id: str, message_ids: Sequence[str]) -> list[Feedback]:
        if not message_ids:
            return []
        async with self._sessions() as session:
            rows = await session.scalars(
                select(FeedbackRow)
                .where(
                    FeedbackRow.tenant_id == tenant_id,
                    FeedbackRow.message_id.in_(list(message_ids)),
                )
                .order_by(FeedbackRow.created_at, FeedbackRow.id)
            )
            return [mappers.feedback_from_row(r) for r in rows]

    async def ratings_by(
        self, tenant_id: str, user_id: str | None, message_ids: Sequence[str]
    ) -> dict[str, Rating]:
        if not message_ids:
            return {}
        async with self._sessions() as session:
            rows = await session.execute(
                select(FeedbackRow.message_id, FeedbackRow.rating).where(
                    FeedbackRow.tenant_id == tenant_id,
                    FeedbackRow.message_id.in_(list(message_ids)),
                    FeedbackRow.user_id.is_not_distinct_from(user_id),
                )
            )
            return {message_id: Rating(rating) for message_id, rating in rows}

    async def list_for_knowledge(self, tenant_id: str, knowledge_id: str) -> list[Feedback]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(FeedbackRow)
                .where(FeedbackRow.tenant_id == tenant_id, FeedbackRow.knowledge_id == knowledge_id)
                .order_by(FeedbackRow.created_at, FeedbackRow.id)
            )
            return [mappers.feedback_from_row(r) for r in rows]

    async def list_since(
        self, tenant_id: str, since: datetime, *, rating: Rating
    ) -> list[Feedback]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(FeedbackRow)
                .where(
                    FeedbackRow.tenant_id == tenant_id,
                    FeedbackRow.created_at >= since,
                    FeedbackRow.rating == rating.value,
                )
                .order_by(FeedbackRow.created_at, FeedbackRow.id)
            )
            return [mappers.feedback_from_row(r) for r in rows]


class SqlKnowledgeRepository:
    """Verified answers and SQL examples tables."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def save_verified_answer(self, answer: VerifiedAnswer) -> None:
        async with self._sessions.begin() as session:
            await session.merge(mappers.verified_answer_to_row(answer))

    async def get_verified_answer(self, tenant_id: str, answer_id: str) -> VerifiedAnswer | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(VerifiedAnswerRow).where(
                    VerifiedAnswerRow.tenant_id == tenant_id, VerifiedAnswerRow.id == answer_id
                )
            )
            return mappers.verified_answer_from_row(row) if row else None

    async def list_verified_answers(
        self, tenant_id: str, *, status: ReviewStatus | None = None
    ) -> list[VerifiedAnswer]:
        query = select(VerifiedAnswerRow).where(VerifiedAnswerRow.tenant_id == tenant_id)
        if status is not None:
            query = query.where(VerifiedAnswerRow.status == status.value)
        async with self._sessions() as session:
            rows = await session.scalars(query.order_by(VerifiedAnswerRow.id))
            return [mappers.verified_answer_from_row(r) for r in rows]

    async def get_verified_answers(
        self, tenant_id: str, answer_ids: Sequence[str]
    ) -> list[VerifiedAnswer]:
        if not answer_ids:
            return []
        query = select(VerifiedAnswerRow).where(
            VerifiedAnswerRow.tenant_id == tenant_id, VerifiedAnswerRow.id.in_(set(answer_ids))
        )
        async with self._sessions() as session:
            rows = await session.scalars(query.order_by(VerifiedAnswerRow.id))
            return [mappers.verified_answer_from_row(r) for r in rows]

    async def save_sql_example(self, example: SQLExample) -> None:
        async with self._sessions.begin() as session:
            await session.merge(mappers.sql_example_to_row(example))

    async def get_sql_examples(
        self, tenant_id: str, example_ids: Sequence[str]
    ) -> list[SQLExample]:
        if not example_ids:
            return []
        query = select(SQLExampleRow).where(
            SQLExampleRow.tenant_id == tenant_id, SQLExampleRow.id.in_(set(example_ids))
        )
        async with self._sessions() as session:
            rows = await session.scalars(query.order_by(SQLExampleRow.id))
            return [mappers.sql_example_from_row(r) for r in rows]

    async def get_sql_example(self, tenant_id: str, example_id: str) -> SQLExample | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(SQLExampleRow).where(
                    SQLExampleRow.tenant_id == tenant_id, SQLExampleRow.id == example_id
                )
            )
            return mappers.sql_example_from_row(row) if row else None

    async def list_sql_examples(
        self, tenant_id: str, *, status: ReviewStatus | None = None
    ) -> list[SQLExample]:
        query = select(SQLExampleRow).where(SQLExampleRow.tenant_id == tenant_id)
        if status is not None:
            query = query.where(SQLExampleRow.status == status.value)
        async with self._sessions() as session:
            rows = await session.scalars(query.order_by(SQLExampleRow.id))
            return [mappers.sql_example_from_row(r) for r in rows]


class SqlSchemaAnnotationRepository:
    """Admin descriptions of shop tables and columns."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def list_annotations(
        self, tenant_id: str, *, table_name: str | None = None
    ) -> list[SchemaAnnotation]:
        query = select(SchemaAnnotationRow).where(SchemaAnnotationRow.tenant_id == tenant_id)
        if table_name is not None:
            query = query.where(SchemaAnnotationRow.table_name == table_name)
        order = (SchemaAnnotationRow.table_name, SchemaAnnotationRow.column_name)
        async with self._sessions() as session:
            rows = await session.scalars(query.order_by(*order))
            return [mappers.schema_annotation_from_row(r) for r in rows]

    async def replace_table_annotations(
        self, tenant_id: str, table_name: str, annotations: Sequence[SchemaAnnotation]
    ) -> None:
        if any(a.tenant_id != tenant_id or a.table_name != table_name for a in annotations):
            raise ValueError("annotations must belong to the given tenant and table")
        async with self._sessions.begin() as session:
            await session.execute(
                delete(SchemaAnnotationRow).where(
                    SchemaAnnotationRow.tenant_id == tenant_id,
                    SchemaAnnotationRow.table_name == table_name,
                )
            )
            session.add_all(mappers.schema_annotation_to_row(a) for a in annotations)


class SqlUserRepository:
    """Users table. ``get_by_email`` is the one lookup without a tenant filter (login)."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(self, user: User) -> None:
        try:
            async with self._sessions.begin() as session:
                session.add(mappers.user_to_row(user))
        except IntegrityError as exc:
            # The unique e-mail index decides, so two scripts at once cannot both succeed.
            raise Conflict("A user with this e-mail address already exists") from exc

    async def get(self, tenant_id: str, user_id: str) -> User | None:
        async with self._sessions() as session:
            row = await session.get(UserRow, user_id)
            return mappers.user_from_row(row) if row and row.tenant_id == tenant_id else None

    async def get_by_email(self, email: str) -> User | None:
        async with self._sessions() as session:
            row = await session.scalar(select(UserRow).where(UserRow.email == email))
            return mappers.user_from_row(row) if row else None

    async def save(self, user: User) -> None:
        async with self._sessions.begin() as session:
            result = await session.execute(
                update(UserRow)
                .where(UserRow.id == user.id, UserRow.tenant_id == user.tenant_id)
                .values(
                    password_hash=user.password_hash,
                    role=user.role.value,
                    active=user.active,
                    updated_at=user.updated_at,
                )
            )
            if not getattr(result, "rowcount", 0):
                raise NotFound("User not found")

    async def count(self, tenant_id: str, *, role: UserRole | None = None) -> int:
        query = select(func.count()).select_from(UserRow).where(UserRow.tenant_id == tenant_id)
        if role is not None:
            query = query.where(UserRow.role == role.value)
        async with self._sessions() as session:
            return int(await session.scalar(query) or 0)


class SqlRefreshTokenRepository:
    """Refresh tokens table. Looked up by hash: the token itself tells the tenant."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(self, token: RefreshToken) -> None:
        async with self._sessions.begin() as session:
            session.add(mappers.refresh_token_to_row(token))

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        query = select(RefreshTokenRow).where(RefreshTokenRow.token_hash == token_hash)
        async with self._sessions() as session:
            row = await session.scalar(query)
            return mappers.refresh_token_from_row(row) if row else None

    async def use(self, token_id: str, now: datetime) -> bool:
        async with self._sessions.begin() as session:
            result = await session.execute(
                update(RefreshTokenRow)
                .where(
                    RefreshTokenRow.id == token_id,
                    RefreshTokenRow.used_at.is_(None),
                    RefreshTokenRow.revoked_at.is_(None),
                )
                .values(used_at=now, updated_at=now)
            )
            return bool(getattr(result, "rowcount", 0))

    async def revoke_family(self, family_id: str, now: datetime) -> int:
        return await self._revoke(RefreshTokenRow.family_id == family_id, now)

    async def revoke_user(self, tenant_id: str, user_id: str, now: datetime) -> int:
        return await self._revoke(
            and_(RefreshTokenRow.tenant_id == tenant_id, RefreshTokenRow.user_id == user_id), now
        )

    async def _revoke(self, condition: ColumnElement[bool], now: datetime) -> int:
        async with self._sessions.begin() as session:
            result = await session.execute(
                update(RefreshTokenRow)
                .where(condition, RefreshTokenRow.revoked_at.is_(None))
                .values(revoked_at=now, updated_at=now)
            )
            return int(getattr(result, "rowcount", 0))

    async def delete_expired(self, now: datetime) -> int:
        async with self._sessions.begin() as session:
            result = await session.execute(
                delete(RefreshTokenRow).where(RefreshTokenRow.expires_at <= now)
            )
            return int(getattr(result, "rowcount", 0))


class SqlWidgetKeyRepository:
    """Widget keys table. ``get_by_public_key`` is the one lookup without a tenant filter."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def add(self, key: WidgetKey) -> None:
        async with self._sessions.begin() as session:
            session.add(mappers.widget_key_to_row(key))

    async def get(self, tenant_id: str, key_id: str) -> WidgetKey | None:
        async with self._sessions() as session:
            row = await session.get(WidgetKeyRow, key_id)
            return mappers.widget_key_from_row(row) if row and row.tenant_id == tenant_id else None

    async def get_by_public_key(self, public_key: str) -> WidgetKey | None:
        query = select(WidgetKeyRow).where(WidgetKeyRow.public_key == public_key)
        async with self._sessions() as session:
            row = await session.scalar(query)
            return mappers.widget_key_from_row(row) if row else None

    async def list(self, tenant_id: str) -> list[WidgetKey]:
        query = (
            select(WidgetKeyRow)
            .where(WidgetKeyRow.tenant_id == tenant_id)
            .order_by(WidgetKeyRow.created_at.desc(), WidgetKeyRow.id.desc())
        )
        async with self._sessions() as session:
            return [mappers.widget_key_from_row(row) for row in await session.scalars(query)]

    async def save(self, key: WidgetKey) -> None:
        async with self._sessions.begin() as session:
            result = await session.execute(
                update(WidgetKeyRow)
                .where(WidgetKeyRow.id == key.id, WidgetKeyRow.tenant_id == key.tenant_id)
                .values(
                    name=key.name,
                    allowed_origins=list(key.allowed_origins),
                    allow_shop_data=key.allow_shop_data,
                    active=key.active,
                    updated_at=key.updated_at,
                )
            )
            if not getattr(result, "rowcount", 0):
                raise NotFound("Widget key not found")
