"""In-memory fakes of every domain port, for fast unit tests."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from kbbot.core.errors import Conflict, NotFound, ValidationFailed
from kbbot.domain.models import (
    Chunk,
    Conversation,
    Document,
    Feedback,
    FetchedResource,
    IngestionJob,
    JobStatus,
    KnowledgeKind,
    LLMMessage,
    LLMResult,
    Message,
    ParsedDocument,
    Rating,
    RefreshToken,
    RetrievedChunk,
    ReviewStatus,
    Role,
    SchemaAnnotation,
    Source,
    SourceStatus,
    SQLExample,
    SQLResult,
    TableSchema,
    Tenant,
    TextChunk,
    TokenUsage,
    UsageCollector,
    User,
    UserRole,
    VectorHit,
    VectorRecord,
    VerifiedAnswer,
    WidgetKey,
    freeze,
    utcnow,
)
from kbbot.domain.ports import (
    ChunkerPort,
    ClockPort,
    ConversationRepository,
    DocumentRepository,
    EmbedderPort,
    FeedbackRepository,
    FileStorePort,
    IngestionJobRepository,
    JobHandler,
    JobQueuePort,
    KnowledgeRepository,
    LLMPort,
    ParserPort,
    RerankerPort,
    SchemaAnnotationRepository,
    ShopDatabasePort,
    StructuredT,
    TenantRepository,
    VectorStorePort,
    WebFetcherPort,
)

# Keep Bangla vowel signs inside words (plain \w splits "ফেরত" into "ফ" and "রত").
_WORD = re.compile(r"[\w\u0980-\u09FF]+", re.UNICODE)


def tokens(text: str) -> list[str]:
    """Lower-cased word tokens (works for Bangla too)."""
    return [t.lower() for t in _WORD.findall(text)]


# --------------------------------------------------------------------------- models


class FakeLLM:
    """Returns scripted responses in order and records every prompt."""

    def __init__(self, responses: Sequence[str] = (), model: str = "fake-llm") -> None:
        self.responses = list(responses)
        self.calls: list[list[LLMMessage]] = []
        self._model = model

    @property
    def model_name(self) -> str:
        return self._model

    def _next(self, messages: Sequence[LLMMessage]) -> str:
        self.calls.append(list(messages))
        if not self.responses:
            raise AssertionError("FakeLLM has no scripted response left")
        return self.responses.pop(0)

    async def complete(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        text = self._next(messages)
        return LLMResult(
            text=text,
            model=self._model,
            usage=TokenUsage(prompt_tokens=len(messages), completion_tokens=len(text.split())),
        )

    async def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        usage: UsageCollector | None = None,
    ) -> AsyncIterator[str]:
        text = self._next(messages)
        for i, word in enumerate(text.split(" ")):
            yield word if i == 0 else f" {word}"
        self._spend(usage)

    async def complete_json(
        self,
        messages: Sequence[LLMMessage],
        schema: type[StructuredT],
        *,
        temperature: float | None = None,
        usage: UsageCollector | None = None,
    ) -> StructuredT:
        answer = schema.model_validate_json(self._next(messages))
        self._spend(usage)
        return answer

    @staticmethod
    def _spend(usage: UsageCollector | None) -> None:
        """Every call costs 10 prompt and 5 completion tokens."""
        if usage is not None:
            usage.add(TokenUsage(prompt_tokens=10, completion_tokens=5))


class FailingLLM(FakeLLM):
    """Raises ``error`` for every structured call."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    async def complete_json(
        self,
        messages: Sequence[LLMMessage],
        schema: type[StructuredT],
        *,
        temperature: float | None = None,
        usage: UsageCollector | None = None,
    ) -> StructuredT:
        self.calls.append(list(messages))
        raise self.error


class FakeEmbedder:
    """Deterministic hashed bag-of-words vectors: texts sharing words are similar."""

    def __init__(self, dimension: int = 32) -> None:
        self._dimension = dimension
        self.calls = 0

    @property
    def dimension(self) -> int:
        return self._dimension

    def vector(self, text: str) -> list[float]:
        vec = [0.0] * self._dimension
        for token in tokens(text) or [text]:
            digest = hashlib.sha256(token.encode()).digest()
            vec[int.from_bytes(digest[:4], "big") % self._dimension] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        return [self.vector(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        self.calls += 1
        return self.vector(text)

    async def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        return [self.vector(t) for t in texts]


class FakeReranker:
    """Re-orders by word overlap with the query."""

    async def rerank(
        self, query: str, candidates: Sequence[RetrievedChunk], top_n: int
    ) -> list[RetrievedChunk]:
        query_tokens = set(tokens(query))
        scored = [
            replace(c, score=float(len(query_tokens & set(tokens(c.text))))) for c in candidates
        ]
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:top_n]


# --------------------------------------------------------------------------- vector store


class InMemoryVectorStore:
    """Cosine KNN and word-overlap keyword search over a dict."""

    def __init__(self) -> None:
        self.records: dict[str, VectorRecord] = {}

    async def upsert(self, records: Sequence[VectorRecord]) -> None:
        for record in records:
            self.records[record.id] = record

    async def delete_by_document(
        self, tenant_id: str, document_id: str, *, keep_ids: Sequence[str] = ()
    ) -> int:
        keep = set(keep_ids)
        doomed = [
            r.id
            for r in self.records.values()
            if r.tenant_id == tenant_id and r.document_id == document_id and r.id not in keep
        ]
        for record_id in doomed:
            del self.records[record_id]
        return len(doomed)

    async def delete_ids(self, tenant_id: str, ids: Sequence[str]) -> int:
        doomed = [i for i in ids if i in self.records and self.records[i].tenant_id == tenant_id]
        for record_id in doomed:
            del self.records[record_id]
        return len(doomed)

    async def list_ids(self, tenant_id: str, kind: KnowledgeKind) -> list[str]:
        return sorted(
            r.id for r in self.records.values() if r.tenant_id == tenant_id and r.kind == kind
        )

    def _candidates(self, tenant_id: str, kinds: Sequence[KnowledgeKind]) -> list[VectorRecord]:
        return [r for r in self.records.values() if r.tenant_id == tenant_id and r.kind in kinds]

    @staticmethod
    def _hit(record: VectorRecord, score: float) -> VectorHit:
        return VectorHit(
            id=record.id,
            kind=record.kind,
            score=score,
            text=record.text,
            document_id=record.document_id,
            metadata=record.metadata,
        )

    async def search_vector(
        self,
        query_vec: Sequence[float],
        tenant_id: str,
        kinds: Sequence[KnowledgeKind],
        k: int,
    ) -> list[VectorHit]:
        hits = [
            self._hit(r, sum(a * b for a, b in zip(query_vec, r.embedding, strict=True)))
            for r in self._candidates(tenant_id, kinds)
        ]
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:k]

    async def search_keyword(
        self,
        query: str,
        tenant_id: str,
        kinds: Sequence[KnowledgeKind],
        k: int,
    ) -> list[VectorHit]:
        query_tokens = set(tokens(query))
        hits = []
        for record in self._candidates(tenant_id, kinds):
            overlap = len(query_tokens & set(tokens(record.text)))
            if overlap:
                hits.append(self._hit(record, float(overlap)))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:k]


# --------------------------------------------------------------------------- repositories


class InMemoryTenantRepository:
    def __init__(self) -> None:
        self.items: dict[str, Tenant] = {}

    async def add(self, tenant: Tenant) -> None:
        self.items[tenant.id] = tenant

    async def get(self, tenant_id: str) -> Tenant | None:
        return self.items.get(tenant_id)

    async def list_all(self) -> list[Tenant]:
        return sorted(self.items.values(), key=lambda t: t.id)


class InMemoryDocumentRepository:
    def __init__(self) -> None:
        self.sources: dict[str, Source] = {}
        self.documents: dict[str, Document] = {}
        self.chunks: dict[str, Chunk] = {}

    async def save_source(self, source: Source) -> None:
        self.sources[source.id] = source

    async def get_source(self, tenant_id: str, source_id: str) -> Source | None:
        source = self.sources.get(source_id)
        return source if source and source.tenant_id == tenant_id else None

    async def list_sources(self, tenant_id: str) -> list[Source]:
        return [s for s in self.sources.values() if s.tenant_id == tenant_id]

    async def set_source_status(self, tenant_id: str, source_id: str, status: SourceStatus) -> None:
        if (source := await self.get_source(tenant_id, source_id)) is not None:
            self.sources[source_id] = replace(source, status=status, updated_at=utcnow())

    async def delete_source(self, tenant_id: str, source_id: str) -> bool:
        if await self.get_source(tenant_id, source_id) is None:
            return False
        for document in await self.list_documents(tenant_id, source_id=source_id):
            await self.delete_document(tenant_id, document.id)
        del self.sources[source_id]
        return True

    async def save_document(self, document: Document) -> None:
        self.documents[document.id] = document

    async def get_document(self, tenant_id: str, document_id: str) -> Document | None:
        document = self.documents.get(document_id)
        return document if document and document.tenant_id == tenant_id else None

    async def get_document_by_uri(self, tenant_id: str, uri: str) -> Document | None:
        return next(
            (d for d in self.documents.values() if d.tenant_id == tenant_id and d.uri == uri),
            None,
        )

    async def list_documents(
        self, tenant_id: str, *, source_id: str | None = None
    ) -> list[Document]:
        return [
            d
            for d in self.documents.values()
            if d.tenant_id == tenant_id and (source_id is None or d.source_id == source_id)
        ]

    async def delete_document(self, tenant_id: str, document_id: str) -> bool:
        if await self.get_document(tenant_id, document_id) is None:
            return False
        del self.documents[document_id]
        self.chunks = {k: c for k, c in self.chunks.items() if c.document_id != document_id}
        return True

    async def replace_chunks(
        self, tenant_id: str, document_id: str, chunks: Sequence[Chunk]
    ) -> None:
        self.chunks = {
            k: c
            for k, c in self.chunks.items()
            if not (c.tenant_id == tenant_id and c.document_id == document_id)
        }
        for chunk in chunks:
            self.chunks[chunk.id] = chunk

    async def save_document_with_chunks(self, document: Document, chunks: Sequence[Chunk]) -> None:
        await self.save_document(document)
        await self.replace_chunks(document.tenant_id, document.id, chunks)

    async def list_chunks(self, tenant_id: str, document_id: str) -> list[Chunk]:
        found = [
            c
            for c in self.chunks.values()
            if c.tenant_id == tenant_id and c.document_id == document_id
        ]
        return sorted(found, key=lambda c: c.position)

    async def get_chunks(self, tenant_id: str, chunk_ids: Sequence[str]) -> list[Chunk]:
        return [
            self.chunks[i]
            for i in chunk_ids
            if i in self.chunks and self.chunks[i].tenant_id == tenant_id
        ]

    async def chunk_counts(self, tenant_id: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for chunk in self.chunks.values():
            if chunk.tenant_id == tenant_id:
                counts[chunk.document_id] = counts.get(chunk.document_id, 0) + 1
        return counts


class InMemoryIngestionJobRepository:
    def __init__(self) -> None:
        self.items: dict[str, IngestionJob] = {}

    async def save(self, job: IngestionJob) -> None:
        self.items[job.id] = job

    async def get(self, tenant_id: str, job_id: str) -> IngestionJob | None:
        job = self.items.get(job_id)
        return job if job and job.tenant_id == tenant_id else None

    async def list_recent(self, tenant_id: str, *, limit: int = 50) -> list[IngestionJob]:
        found = [j for j in self.items.values() if j.tenant_id == tenant_id]
        found.sort(key=lambda j: (j.created_at, j.id), reverse=True)
        return found[:limit]

    async def list_unfinished(self) -> list[IngestionJob]:
        found = [j for j in self.items.values() if not j.finished]
        return sorted(found, key=lambda j: (j.created_at, j.id))


class InMemoryConversationRepository:
    def __init__(self) -> None:
        self.conversations: dict[str, Conversation] = {}
        self.messages: list[Message] = []

    async def save_conversation(self, conversation: Conversation) -> None:
        self.conversations[conversation.id] = conversation

    async def get_conversation(self, tenant_id: str, conversation_id: str) -> Conversation | None:
        conversation = self.conversations.get(conversation_id)
        return conversation if conversation and conversation.tenant_id == tenant_id else None

    async def list_conversations(
        self,
        tenant_id: str,
        user_id: str,
        *,
        limit: int,
        before: tuple[datetime, str] | None = None,
    ) -> list[Conversation]:
        found = [
            c
            for c in self.conversations.values()
            if (c.tenant_id, c.user_id) == (tenant_id, user_id)
            and (before is None or (c.updated_at, c.id) < before)
        ]
        return sorted(found, key=lambda c: (c.updated_at, c.id), reverse=True)[:limit]

    async def add_message(self, message: Message) -> None:
        self.messages.append(message)

    async def get_message(self, tenant_id: str, message_id: str) -> Message | None:
        return next(
            (m for m in self.messages if m.id == message_id and m.tenant_id == tenant_id), None
        )

    async def list_messages(
        self, tenant_id: str, conversation_id: str, *, limit: int | None = None
    ) -> list[Message]:
        found = [
            m
            for m in self.messages
            if m.tenant_id == tenant_id and m.conversation_id == conversation_id
        ]
        return found[-limit:] if limit else found

    async def get_messages(self, tenant_id: str, message_ids: Sequence[str]) -> list[Message]:
        return [m for m in self.messages if m.tenant_id == tenant_id and m.id in message_ids]

    async def list_unanswered(self, tenant_id: str, since: datetime) -> list[Message]:
        return [
            m
            for m in self.messages
            if m.tenant_id == tenant_id
            and m.created_at >= since
            and m.role is Role.ASSISTANT
            and m.metadata.get("answered") is False
            and not m.metadata.get("blocked")
            and not m.metadata.get("error")
        ]


class InMemoryFeedbackRepository:
    def __init__(self) -> None:
        self.items: list[Feedback] = []

    async def save(self, feedback: Feedback) -> None:
        key = (feedback.tenant_id, feedback.message_id, feedback.user_id)
        self.items = [f for f in self.items if (f.tenant_id, f.message_id, f.user_id) != key]
        self.items.append(feedback)

    async def list_for_message(self, tenant_id: str, message_id: str) -> list[Feedback]:
        return [f for f in self.items if f.tenant_id == tenant_id and f.message_id == message_id]

    async def list_for_messages(self, tenant_id: str, message_ids: Sequence[str]) -> list[Feedback]:
        return [f for f in self.items if f.tenant_id == tenant_id and f.message_id in message_ids]

    async def ratings_by(
        self, tenant_id: str, user_id: str | None, message_ids: Sequence[str]
    ) -> dict[str, Rating]:
        return {
            f.message_id: f.rating
            for f in self.items
            if (f.tenant_id, f.user_id) == (tenant_id, user_id) and f.message_id in message_ids
        }

    async def list_for_knowledge(self, tenant_id: str, knowledge_id: str) -> list[Feedback]:
        return [
            f for f in self.items if f.tenant_id == tenant_id and f.knowledge_id == knowledge_id
        ]

    async def list_since(
        self, tenant_id: str, since: datetime, *, rating: Rating
    ) -> list[Feedback]:
        return [
            f
            for f in self.items
            if f.tenant_id == tenant_id and f.created_at >= since and f.rating is rating
        ]


class InMemorySchemaAnnotationRepository:
    def __init__(self) -> None:
        self.items: list[SchemaAnnotation] = []

    async def list_annotations(
        self, tenant_id: str, *, table_name: str | None = None
    ) -> list[SchemaAnnotation]:
        found = [
            a for a in self.items if a.tenant_id == tenant_id and table_name in (None, a.table_name)
        ]
        return sorted(found, key=lambda a: (a.table_name, a.column_name or ""))

    async def replace_table_annotations(
        self, tenant_id: str, table_name: str, annotations: Sequence[SchemaAnnotation]
    ) -> None:
        if any(a.tenant_id != tenant_id or a.table_name != table_name for a in annotations):
            raise ValueError("annotations must belong to the given tenant and table")
        keys = [(a.column_name or "") for a in annotations]
        if len(set(keys)) != len(keys):
            raise ValueError("one annotation per column")  # the SQL unique index
        self.items = [
            a for a in self.items if (a.tenant_id, a.table_name) != (tenant_id, table_name)
        ]
        self.items.extend(annotations)


class InMemoryUserRepository:
    def __init__(self) -> None:
        self.items: dict[str, User] = {}

    async def add(self, user: User) -> None:
        if any(u.email == user.email for u in self.items.values()):
            raise Conflict("A user with this e-mail address already exists")
        self.items[user.id] = user

    async def get(self, tenant_id: str, user_id: str) -> User | None:
        user = self.items.get(user_id)
        return user if user and user.tenant_id == tenant_id else None

    async def get_by_email(self, email: str) -> User | None:
        return next((u for u in self.items.values() if u.email == email), None)

    async def save(self, user: User) -> None:
        stored = self.items.get(user.id)
        if stored is None or stored.tenant_id != user.tenant_id:
            raise NotFound("User not found")
        self.items[user.id] = user

    async def count(self, tenant_id: str, *, role: UserRole | None = None) -> int:
        return sum(u.tenant_id == tenant_id and role in (None, u.role) for u in self.items.values())


class InMemoryKnowledgeRepository:
    def __init__(self) -> None:
        self.answers: dict[str, VerifiedAnswer] = {}
        self.examples: dict[str, SQLExample] = {}

    async def save_verified_answer(self, answer: VerifiedAnswer) -> None:
        self.answers[answer.id] = answer

    async def get_verified_answer(self, tenant_id: str, answer_id: str) -> VerifiedAnswer | None:
        answer = self.answers.get(answer_id)
        return answer if answer and answer.tenant_id == tenant_id else None

    async def list_verified_answers(
        self, tenant_id: str, *, status: ReviewStatus | None = None
    ) -> list[VerifiedAnswer]:
        return [
            a
            for a in self.answers.values()
            if a.tenant_id == tenant_id and (status is None or a.status is status)
        ]

    async def get_verified_answers(
        self, tenant_id: str, answer_ids: Sequence[str]
    ) -> list[VerifiedAnswer]:
        found = (self.answers.get(i) for i in dict.fromkeys(answer_ids))
        return [a for a in found if a is not None and a.tenant_id == tenant_id]

    async def save_sql_example(self, example: SQLExample) -> None:
        self.examples[example.id] = example

    async def get_sql_example(self, tenant_id: str, example_id: str) -> SQLExample | None:
        example = self.examples.get(example_id)
        return example if example and example.tenant_id == tenant_id else None

    async def get_sql_examples(
        self, tenant_id: str, example_ids: Sequence[str]
    ) -> list[SQLExample]:
        found = (self.examples.get(i) for i in dict.fromkeys(example_ids))
        return [e for e in found if e is not None and e.tenant_id == tenant_id]

    async def list_sql_examples(
        self, tenant_id: str, *, status: ReviewStatus | None = None
    ) -> list[SQLExample]:
        return [
            e
            for e in self.examples.values()
            if e.tenant_id == tenant_id and (status is None or e.status is status)
        ]


# --------------------------------------------------------------------------- services


class FakeShopDatabase:
    """Returns scripted results (or raises scripted errors) and records executed SQL."""

    def __init__(
        self,
        tables: Sequence[TableSchema] = (),
        results: Sequence[SQLResult | Exception] = (),
    ) -> None:
        self.tables = list(tables)
        self.results = list(results)
        self.executed: list[str] = []
        self.params: list[dict[str, Any]] = []

    async def get_schema(self) -> list[TableSchema]:
        return list(self.tables)

    async def execute_readonly(
        self, sql: str, *, params: Mapping[str, Any] | None = None, timeout_s: float = 5.0
    ) -> SQLResult:
        self.executed.append(sql)
        self.params.append(dict(params or {}))
        if not self.results:
            return SQLResult(columns=(), rows=())
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class FakeParser:
    """Reads UTF-8 text; the first Markdown heading (or the file name) is the title."""

    def supports(self, filename: str, content_type: str | None = None) -> bool:
        return filename.lower().endswith((".md", ".txt"))

    async def parse(
        self, data: bytes, filename: str, content_type: str | None = None
    ) -> ParsedDocument:
        text = data.decode("utf-8")
        title = next(
            (line[2:].strip() for line in text.splitlines() if line.startswith("# ")), filename
        )
        return ParsedDocument(title=title, markdown=text, metadata=freeze({"filename": filename}))


class FakeChunker:
    """Splits on blank lines."""

    def chunk(self, document: ParsedDocument) -> list[TextChunk]:
        parts = [p.strip() for p in document.markdown.split("\n\n") if p.strip()]
        return [TextChunk(text=p, position=i) for i, p in enumerate(parts)]


class InMemoryJobQueue:
    """Runs a registered handler inline when a job is enqueued."""

    def __init__(self, handlers: Mapping[str, JobHandler] | None = None) -> None:
        self.handlers = dict(handlers or {})
        self.jobs: dict[str, IngestionJob] = {}

    async def enqueue(
        self,
        *,
        tenant_id: str,
        kind: str,
        payload: Mapping[str, Any],
        source_id: str | None = None,
    ) -> IngestionJob:
        job = IngestionJob(tenant_id=tenant_id, kind=kind, source_id=source_id)
        self.jobs[job.id] = job
        handler = self.handlers.get(kind)
        if handler is not None:
            running = replace(job, status=JobStatus.RUNNING)
            try:
                self.jobs[job.id] = await handler(running, payload)
            except Exception as exc:
                self.jobs[job.id] = replace(running, status=JobStatus.FAILED, error=str(exc))
        return job

    async def get(self, tenant_id: str, job_id: str) -> IngestionJob | None:
        job = self.jobs.get(job_id)
        return job if job and job.tenant_id == tenant_id else None


class FakeWebFetcher:
    """Serves scripted pages (or raises scripted errors) by URL and records fetched URLs."""

    def __init__(self, pages: Mapping[str, FetchedResource | Exception] | None = None) -> None:
        self.pages: dict[str, FetchedResource | Exception] = dict(pages or {})
        self.fetched: list[str] = []

    def page(self, url: str, body: str, content_type: str = "text/html; charset=utf-8") -> None:
        self.pages[url] = FetchedResource(
            url=url, final_url=url, content=body.encode(), content_type=content_type
        )

    async def check(self, url: str) -> str:
        if not url.startswith(("http://", "https://")):
            raise ValidationFailed("Only http and https URLs can be ingested")
        return url

    async def fetch(self, url: str) -> FetchedResource:
        self.fetched.append(url)
        page = self.pages.get(url)
        if page is None:
            raise NotFound(f"Page not found (HTTP 404): {url}")
        if isinstance(page, Exception):
            raise page
        return page


class InMemoryFileStore:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def save(self, key: str, data: bytes) -> None:
        self.files[key] = data

    async def read(self, key: str) -> bytes:
        if key not in self.files:
            raise NotFound("The uploaded file is no longer stored; upload it again")
        return self.files[key]

    async def delete(self, key: str) -> None:
        self.files.pop(key, None)


class FixedClock:
    """A clock that only moves when told to."""

    def __init__(self, start: datetime | None = None) -> None:
        self.current = start or datetime(2026, 1, 1, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def advance(self, **delta: float) -> None:
        self.current += timedelta(**delta)


# Static conformance checks: mypy verifies each fake satisfies its port.
if __debug__:
    _llm: LLMPort = FakeLLM()
    _embedder: EmbedderPort = FakeEmbedder()
    _reranker: RerankerPort = FakeReranker()
    _vectors: VectorStorePort = InMemoryVectorStore()
    _tenants: TenantRepository = InMemoryTenantRepository()
    _documents: DocumentRepository = InMemoryDocumentRepository()
    _jobs_repo: IngestionJobRepository = InMemoryIngestionJobRepository()
    _conversations: ConversationRepository = InMemoryConversationRepository()
    _feedback: FeedbackRepository = InMemoryFeedbackRepository()
    _knowledge: KnowledgeRepository = InMemoryKnowledgeRepository()
    _annotations: SchemaAnnotationRepository = InMemorySchemaAnnotationRepository()
    _shop: ShopDatabasePort = FakeShopDatabase()
    _parser: ParserPort = FakeParser()
    _chunker: ChunkerPort = FakeChunker()
    _queue: JobQueuePort = InMemoryJobQueue()
    _clock: ClockPort = FixedClock()
    _fetcher: WebFetcherPort = FakeWebFetcher()
    _files: FileStorePort = InMemoryFileStore()


class FakePasswordHasher:
    """Readable, instant "hashes", so tests can see which password was stored and checked."""

    def __init__(self) -> None:
        self.hashed: list[str] = []
        self.verified: list[tuple[str, str]] = []
        self.outdated: set[str] = set()  # hashes needs_rehash reports

    async def hash(self, password: str) -> str:
        self.hashed.append(password)
        return f"hashed:{password}"

    async def verify(self, password_hash: str, password: str) -> bool:
        self.verified.append((password_hash, password))
        return password_hash in (f"hashed:{password}", f"old:{password}")

    def needs_rehash(self, password_hash: str) -> bool:
        return not password_hash.startswith("hashed:")


class InMemoryRefreshTokenRepository:
    def __init__(self) -> None:
        self.items: dict[str, RefreshToken] = {}
        self.expired_deleted_at: list[datetime] = []
        self.lose_races = False  # use() fails as if another request had just used the token

    async def add(self, token: RefreshToken) -> None:
        self.items[token.id] = token

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        return next((t for t in self.items.values() if t.token_hash == token_hash), None)

    async def use(self, token_id: str, now: datetime) -> bool:
        token = self.items[token_id]
        if self.lose_races or token.used_at is not None or token.revoked_at is not None:
            return False
        self.items[token_id] = replace(token, used_at=now, updated_at=now)
        return True

    async def revoke_family(self, family_id: str, now: datetime) -> int:
        return self._revoke(lambda t: t.family_id == family_id, now)

    async def revoke_user(self, tenant_id: str, user_id: str, now: datetime) -> int:
        return self._revoke(lambda t: (t.tenant_id, t.user_id) == (tenant_id, user_id), now)

    def _revoke(self, matches: Callable[[RefreshToken], bool], now: datetime) -> int:
        open_ = [t for t in self.items.values() if matches(t) and t.revoked_at is None]
        for token in open_:
            self.items[token.id] = replace(token, revoked_at=now, updated_at=now)
        return len(open_)

    async def delete_expired(self, now: datetime) -> int:
        self.expired_deleted_at.append(now)
        gone = [k for k, t in self.items.items() if t.expires_at <= now]
        for key in gone:
            del self.items[key]
        return len(gone)


class InMemoryWidgetKeyRepository:
    def __init__(self) -> None:
        self.items: dict[str, WidgetKey] = {}

    async def add(self, key: WidgetKey) -> None:
        self.items[key.id] = key

    async def get(self, tenant_id: str, key_id: str) -> WidgetKey | None:
        key = self.items.get(key_id)
        return key if key and key.tenant_id == tenant_id else None

    async def get_by_public_key(self, public_key: str) -> WidgetKey | None:
        return next((k for k in self.items.values() if k.public_key == public_key), None)

    async def list(self, tenant_id: str) -> list[WidgetKey]:
        keys = [k for k in self.items.values() if k.tenant_id == tenant_id]
        return sorted(keys, key=lambda k: (k.created_at, k.id), reverse=True)

    async def save(self, key: WidgetKey) -> None:
        stored = self.items.get(key.id)
        if stored is None or stored.tenant_id != key.tenant_id:
            raise NotFound("Widget key not found")
        self.items[key.id] = key
