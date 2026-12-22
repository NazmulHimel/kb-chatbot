"""Convert between ORM rows and domain entities."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from kbbot.domain.models import (
    Chunk,
    Citation,
    Conversation,
    Document,
    Feedback,
    IngestionJob,
    JobCounts,
    JobStatus,
    Message,
    Rating,
    RefreshToken,
    ReviewStatus,
    Role,
    SchemaAnnotation,
    Source,
    SourceStatus,
    SourceType,
    SQLExample,
    Tenant,
    User,
    UserRole,
    VerifiedAnswer,
    WidgetKey,
    freeze,
)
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


def tenant_to_row(tenant: Tenant) -> TenantRow:
    return TenantRow(id=tenant.id, name=tenant.name, created_at=tenant.created_at)


def tenant_from_row(row: TenantRow) -> Tenant:
    return Tenant(id=row.id, name=row.name, created_at=row.created_at)


def source_to_row(source: Source) -> SourceRow:
    return SourceRow(
        id=source.id,
        tenant_id=source.tenant_id,
        type=source.type.value,
        name=source.name,
        uri=source.uri,
        status=source.status.value,
        metadata_=dict(source.metadata),
        created_at=source.created_at,
        updated_at=source.updated_at,
    )


def source_from_row(row: SourceRow) -> Source:
    return Source(
        id=row.id,
        tenant_id=row.tenant_id,
        type=SourceType(row.type),
        name=row.name,
        uri=row.uri,
        status=SourceStatus(row.status),
        metadata=freeze(row.metadata_),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def document_to_row(document: Document) -> DocumentRow:
    return DocumentRow(
        id=document.id,
        tenant_id=document.tenant_id,
        source_id=document.source_id,
        title=document.title,
        uri=document.uri,
        content_hash=document.content_hash,
        metadata_=dict(document.metadata),
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


def document_from_row(row: DocumentRow) -> Document:
    return Document(
        id=row.id,
        tenant_id=row.tenant_id,
        source_id=row.source_id,
        title=row.title,
        uri=row.uri,
        content_hash=row.content_hash,
        metadata=freeze(row.metadata_),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def chunk_to_row(chunk: Chunk) -> ChunkRow:
    return ChunkRow(
        id=chunk.id,
        tenant_id=chunk.tenant_id,
        document_id=chunk.document_id,
        text=chunk.text,
        position=chunk.position,
        metadata_=dict(chunk.metadata),
        created_at=chunk.created_at,
    )


def chunk_from_row(row: ChunkRow) -> Chunk:
    return Chunk(
        id=row.id,
        tenant_id=row.tenant_id,
        document_id=row.document_id,
        text=row.text,
        position=row.position,
        metadata=freeze(row.metadata_),
        created_at=row.created_at,
    )


def conversation_to_row(conversation: Conversation) -> ConversationRow:
    return ConversationRow(
        id=conversation.id,
        tenant_id=conversation.tenant_id,
        user_id=conversation.user_id,
        title=conversation.title,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
    )


def conversation_from_row(row: ConversationRow) -> Conversation:
    return Conversation(
        id=row.id,
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        title=row.title,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def message_to_row(message: Message) -> MessageRow:
    return MessageRow(
        id=message.id,
        tenant_id=message.tenant_id,
        conversation_id=message.conversation_id,
        role=message.role.value,
        content=message.content,
        citations=[asdict(c) for c in message.citations],
        metadata_=dict(message.metadata),
        created_at=message.created_at,
    )


def message_from_row(row: MessageRow) -> Message:
    return Message(
        id=row.id,
        tenant_id=row.tenant_id,
        conversation_id=row.conversation_id,
        role=Role(row.role),
        content=row.content,
        citations=tuple(Citation(**c) for c in row.citations),
        metadata=freeze(row.metadata_),
        created_at=row.created_at,
    )


def feedback_to_row(feedback: Feedback) -> FeedbackRow:
    return FeedbackRow(
        id=feedback.id,
        tenant_id=feedback.tenant_id,
        message_id=feedback.message_id,
        rating=feedback.rating.value,
        comment=feedback.comment,
        user_id=feedback.user_id,
        knowledge_id=feedback.knowledge_id,
        created_at=feedback.created_at,
    )


def feedback_from_row(row: FeedbackRow) -> Feedback:
    return Feedback(
        id=row.id,
        tenant_id=row.tenant_id,
        message_id=row.message_id,
        rating=Rating(row.rating),
        comment=row.comment,
        user_id=row.user_id,
        knowledge_id=row.knowledge_id,
        created_at=row.created_at,
    )


def verified_answer_to_row(answer: VerifiedAnswer) -> VerifiedAnswerRow:
    return VerifiedAnswerRow(
        id=answer.id,
        tenant_id=answer.tenant_id,
        question=answer.question,
        answer=answer.answer,
        status=answer.status.value,
        source_message_id=answer.source_message_id,
        approvals=answer.approvals,
        edited=answer.edited,
        outdated=answer.outdated,
        created_at=answer.created_at,
        updated_at=answer.updated_at,
    )


def verified_answer_from_row(row: VerifiedAnswerRow) -> VerifiedAnswer:
    return VerifiedAnswer(
        id=row.id,
        tenant_id=row.tenant_id,
        question=row.question,
        answer=row.answer,
        status=ReviewStatus(row.status),
        source_message_id=row.source_message_id,
        approvals=row.approvals,
        edited=row.edited,
        outdated=row.outdated,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def sql_example_to_row(example: SQLExample) -> SQLExampleRow:
    return SQLExampleRow(
        id=example.id,
        tenant_id=example.tenant_id,
        question=example.question,
        sql=example.sql,
        status=example.status.value,
        source_message_id=example.source_message_id,
        approvals=example.approvals,
        edited=example.edited,
        created_at=example.created_at,
        updated_at=example.updated_at,
    )


def sql_example_from_row(row: SQLExampleRow) -> SQLExample:
    return SQLExample(
        id=row.id,
        tenant_id=row.tenant_id,
        question=row.question,
        sql=row.sql,
        status=ReviewStatus(row.status),
        source_message_id=row.source_message_id,
        approvals=row.approvals,
        edited=row.edited,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def job_to_row(job: IngestionJob) -> IngestionJobRow:
    counts: dict[str, Any] = asdict(job.counts)
    return IngestionJobRow(
        id=job.id,
        tenant_id=job.tenant_id,
        kind=job.kind,
        source_id=job.source_id,
        status=job.status.value,
        counts=counts,
        error=job.error,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def job_from_row(row: IngestionJobRow) -> IngestionJob:
    return IngestionJob(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=row.kind,
        source_id=row.source_id,
        status=JobStatus(row.status),
        counts=JobCounts(**row.counts),
        error=row.error,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def schema_annotation_to_row(annotation: SchemaAnnotation) -> SchemaAnnotationRow:
    return SchemaAnnotationRow(
        id=annotation.id,
        tenant_id=annotation.tenant_id,
        table_name=annotation.table_name,
        column_name=annotation.column_name or "",
        description=annotation.description,
        created_at=annotation.created_at,
        updated_at=annotation.updated_at,
    )


def schema_annotation_from_row(row: SchemaAnnotationRow) -> SchemaAnnotation:
    return SchemaAnnotation(
        id=row.id,
        tenant_id=row.tenant_id,
        table_name=row.table_name,
        column_name=row.column_name or None,
        description=row.description,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def user_to_row(user: User) -> UserRow:
    return UserRow(
        id=user.id,
        tenant_id=user.tenant_id,
        email=user.email,
        password_hash=user.password_hash,
        role=user.role.value,
        active=user.active,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


def user_from_row(row: UserRow) -> User:
    return User(
        id=row.id,
        tenant_id=row.tenant_id,
        email=row.email,
        password_hash=row.password_hash,
        role=UserRole(row.role),
        active=row.active,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def refresh_token_to_row(token: RefreshToken) -> RefreshTokenRow:
    return RefreshTokenRow(
        id=token.id,
        tenant_id=token.tenant_id,
        user_id=token.user_id,
        family_id=token.family_id,
        token_hash=token.token_hash,
        expires_at=token.expires_at,
        used_at=token.used_at,
        revoked_at=token.revoked_at,
        created_at=token.created_at,
        updated_at=token.updated_at,
    )


def refresh_token_from_row(row: RefreshTokenRow) -> RefreshToken:
    return RefreshToken(
        id=row.id,
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        family_id=row.family_id,
        token_hash=row.token_hash,
        expires_at=row.expires_at,
        used_at=row.used_at,
        revoked_at=row.revoked_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def widget_key_to_row(key: WidgetKey) -> WidgetKeyRow:
    return WidgetKeyRow(
        id=key.id,
        tenant_id=key.tenant_id,
        public_key=key.public_key,
        name=key.name,
        allowed_origins=list(key.allowed_origins),
        allow_shop_data=key.allow_shop_data,
        active=key.active,
        created_at=key.created_at,
        updated_at=key.updated_at,
    )


def widget_key_from_row(row: WidgetKeyRow) -> WidgetKey:
    return WidgetKey(
        id=row.id,
        tenant_id=row.tenant_id,
        public_key=row.public_key,
        name=row.name,
        allowed_origins=tuple(row.allowed_origins),
        allow_shop_data=row.allow_shop_data,
        active=row.active,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
