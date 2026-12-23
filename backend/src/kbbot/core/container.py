"""Dependency-injection container: the only place that knows concrete adapters."""

from __future__ import annotations

import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from kbbot.application.auth.attempts import LoginAttempts
from kbbot.application.auth.sessions import (
    IssueLogin,
    LogIn,
    LoginState,
    LogOut,
    RefreshLogin,
)
from kbbot.application.chat.answer_question import AnswerQuestion
from kbbot.application.chat.guardrails import Guardrails
from kbbot.application.chat.rewrite import RewriteQuestion
from kbbot.application.chat.router import RouteQuestion
from kbbot.application.ingestion.chunker import StructureAwareChunker
from kbbot.application.ingestion.delete_document import DeleteDocument
from kbbot.application.ingestion.delete_source import DeleteSource
from kbbot.application.ingestion.faq import ImportFaqDocuments
from kbbot.application.ingestion.handlers import IngestionHandlers
from kbbot.application.ingestion.ingest_document import IngestDocument
from kbbot.application.ingestion.submit import SubmitUpload, SubmitUrl
from kbbot.application.insights.inspect_conversation import InspectConversation
from kbbot.application.insights.stats import ReportStats
from kbbot.application.learning.gap_report import ReportGaps
from kbbot.application.learning.library import KnowledgeLibrary
from kbbot.application.learning.outdated import FlagOutdatedAnswers
from kbbot.application.learning.record_feedback import RecordFeedback
from kbbot.application.learning.resync import Resync
from kbbot.application.learning.review import ReviewKnowledge
from kbbot.application.retrieval.retrieve import Retrieve
from kbbot.application.sql.check import CheckSQL
from kbbot.application.sql.examples import ImportSqlExamples
from kbbot.application.sql.generate_sql import GenerateSQL
from kbbot.application.sql.schema_catalog import (
    INDEX_SCHEMA,
    AnnotateTable,
    IndexSchema,
    SchemaCatalog,
)
from kbbot.application.sql.validator import SQLValidator
from kbbot.application.users.manage_users import CreateUser, SetPassword
from kbbot.application.widget.widget_keys import (
    CreateWidgetKey,
    StartWidgetSession,
    UpdateWidgetKey,
)
from kbbot.core.concurrency import KeyedLock
from kbbot.core.config import BACKEND_DIR, Settings
from kbbot.domain.models import IngestionJob, RetrievedChunk
from kbbot.domain.ports import (
    AccessTokenPort,
    ChunkerPort,
    ClockPort,
    ConversationRepository,
    DocumentRepository,
    EmbedderPort,
    FeedbackRepository,
    FileStorePort,
    IngestionJobRepository,
    InsightsRepository,
    KnowledgeRepository,
    LLMPort,
    ParserPort,
    PasswordHasherPort,
    RateLimiterPort,
    RefreshTokenRepository,
    RerankerPort,
    SchemaAnnotationRepository,
    ShopDatabasePort,
    TenantRepository,
    UserRepository,
    WebFetcherPort,
    WidgetKeyRepository,
)
from kbbot.infrastructure.clock import SystemClock
from kbbot.infrastructure.db.engine import create_engine, create_session_factory, ping
from kbbot.infrastructure.db.insights import SqlInsightsRepository
from kbbot.infrastructure.db.migrations import current_revision, head_revision
from kbbot.infrastructure.db.repositories import (
    SqlConversationRepository,
    SqlDocumentRepository,
    SqlFeedbackRepository,
    SqlIngestionJobRepository,
    SqlKnowledgeRepository,
    SqlRefreshTokenRepository,
    SqlSchemaAnnotationRepository,
    SqlTenantRepository,
    SqlUserRepository,
    SqlWidgetKeyRepository,
)
from kbbot.infrastructure.embedding.bge_m3 import BgeM3Embedder
from kbbot.infrastructure.http.fetcher import HttpxWebFetcher
from kbbot.infrastructure.jobs.asyncio_queue import AsyncioJobQueue
from kbbot.infrastructure.jobs.scheduler import PeriodicScheduler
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
from kbbot.infrastructure.security.argon2_hasher import Argon2PasswordHasher
from kbbot.infrastructure.security.jwt_tokens import JwtAccessTokens
from kbbot.infrastructure.security.rate_limits import MemoryRateLimiter
from kbbot.infrastructure.shop.sqlite_shop_db import SqliteShopDatabase
from kbbot.infrastructure.storage.local_files import LocalFileStore
from kbbot.infrastructure.vector.sqlite_vec_store import SqliteVecStore

log = structlog.get_logger(__name__)

ALEMBIC_DIR = BACKEND_DIR / "alembic"

DbStatus = Literal["ok", "outdated", "error"]
# Not at once: the local models are still loading then.
FIRST_RESYNC_AFTER = timedelta(minutes=1)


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
    insights: InsightsRepository
    knowledge: KnowledgeRepository
    schema_annotations: SchemaAnnotationRepository
    users: UserRepository
    refresh_tokens: RefreshTokenRepository
    access_tokens: AccessTokenPort
    widget_keys: WidgetKeyRepository
    rate_limiter: RateLimiterPort
    login_state: LoginState
    llm: LLMPort
    embedder: EmbedderPort
    reranker: RerankerPort
    parser: ParserPort
    chunker: ChunkerPort
    files: FileStorePort
    fetcher: WebFetcherPort
    job_queue: AsyncioJobQueue
    shop: ShopDatabasePort
    migration_head: str | None = None
    clock: ClockPort = field(default_factory=SystemClock)
    password_hasher: PasswordHasherPort = field(default_factory=Argon2PasswordHasher)
    scheduler: PeriodicScheduler = field(default_factory=PeriodicScheduler)
    # One lock table for every ingest/delete use case, so work on a document is serialised.
    document_locks: KeyedLock = field(default_factory=KeyedLock)
    # Schema indexing and annotation saves of one tenant run one at a time.
    schema_locks: KeyedLock = field(default_factory=KeyedLock)
    # Votes and reviews of one learned item run one at a time.
    knowledge_locks: KeyedLock = field(default_factory=KeyedLock)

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
    def guardrails(self) -> Guardrails:
        """Length and prompt-injection checks for chat questions."""
        return Guardrails(max_chars=self.settings.chat.max_question_chars)

    @property
    def rewrite_question(self) -> RewriteQuestion:
        """Make a follow-up question standalone from the recent conversation."""
        return RewriteQuestion(llm=self.llm, history_messages=self.settings.chat.history_messages)

    @property
    def route_question(self) -> RouteQuestion:
        """Documents, shop data, both, or small talk: keyword rules, then the model."""
        return RouteQuestion(llm=self.llm)

    @property
    def answer_question(self) -> AnswerQuestion:
        """The chat pipeline: one message in, a stream of events out."""
        chat = self.settings.chat
        return AnswerQuestion(
            guardrails=self.guardrails,
            rewrite=self.rewrite_question,
            route=self.route_question,
            retrieve=self.retrieve,
            generate_sql=self.generate_sql,
            llm=self.llm,
            conversations=self.conversations,
            history_messages=chat.history_messages,
            max_answer_tokens=chat.max_answer_tokens,
        )

    @property
    def knowledge_library(self) -> KnowledgeLibrary:
        """Verified answers and SQL examples; approving one puts it into the index."""
        return KnowledgeLibrary(
            knowledge=self.knowledge, embedder=self.embedder, vectors=self.vector_store
        )

    @property
    def record_feedback(self) -> RecordFeedback:
        """Store a thumbs up or down and learn from it."""
        return RecordFeedback(
            conversations=self.conversations,
            feedback=self.feedback,
            documents=self.documents,
            library=self.knowledge_library,
            auto_approve_threshold=self.settings.learning.auto_approve_threshold,
            locks=self.knowledge_locks,
        )

    @property
    def review_knowledge(self) -> ReviewKnowledge:
        """Admin decisions about learned answers and SQL examples."""
        check_sql = CheckSQL(
            validator=self.sql_validator,
            catalog=self.schema_catalog,
            shop=self.shop,
            clock=self.clock,
            timeout_s=self.settings.sql.timeout_s,
        )
        return ReviewKnowledge(
            library=self.knowledge_library, check_sql=check_sql, locks=self.knowledge_locks
        )

    @property
    def flag_outdated_answers(self) -> FlagOutdatedAnswers:
        """Learned answers whose source text is about to go: back to review."""
        return FlagOutdatedAnswers(
            library=self.knowledge_library,
            conversations=self.conversations,
            locks=self.knowledge_locks,
        )

    @property
    def resync(self) -> Resync:
        """Queue the jobs that re-check web pages and the shop schema."""
        return Resync(
            tenants=self.tenants,
            documents=self.documents,
            jobs=self.jobs,
            queue=self.job_queue,
            catalog=self.schema_catalog,
            locks=self.document_locks,
        )

    @property
    def report_gaps(self) -> ReportGaps:
        """Questions the bot could not answer well, grouped into topics."""
        return ReportGaps(
            conversations=self.conversations,
            feedback=self.feedback,
            embedder=self.embedder,
            clock=self.clock,
            window_days=self.settings.learning.gap_window_days,
            similarity=self.settings.learning.gap_similarity,
        )

    @property
    def report_stats(self) -> ReportStats:
        """Votes, route mix and time per step."""
        return ReportStats(insights=self.insights, clock=self.clock)

    @property
    def inspect_conversation(self) -> InspectConversation:
        """Any user's conversation with the sources of its answers, for admins."""
        return InspectConversation(
            conversations=self.conversations,
            documents=self.documents,
            knowledge=self.knowledge,
            feedback=self.feedback,
        )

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
            locks=self.document_locks,
            on_chunks_removed=self.flag_outdated_answers.execute,
        )

    @property
    def retrieve(self) -> Retrieve:
        """Hybrid search + fusion + re-ranking + verified answers for one question."""
        rag = self.settings.rag
        return Retrieve(
            embedder=self.embedder,
            vectors=self.vector_store,
            documents=self.documents,
            knowledge=self.knowledge,
            reranker=self.reranker,
            top_k=rag.top_k,
            rerank_top_n=rag.rerank_top_n,
            rrf_k=rag.rrf_k,
            verified_threshold=rag.verified_answer_threshold,
        )

    @property
    def delete_document(self) -> DeleteDocument:
        """Delete a document with its chunks and vectors."""
        return DeleteDocument(
            documents=self.documents,
            vectors=self.vector_store,
            files=self.files,
            locks=self.document_locks,
            on_chunks_removed=self.flag_outdated_answers.execute,
        )

    @property
    def delete_source(self) -> DeleteSource:
        """Delete a source with its documents and its stored file."""
        return DeleteSource(
            documents=self.documents,
            files=self.files,
            delete_document=self.delete_document,
            locks=self.document_locks,
        )

    @property
    def submit_upload(self) -> SubmitUpload:
        """Accept an uploaded file and queue its ingestion."""
        return SubmitUpload(
            documents=self.documents,
            files=self.files,
            queue=self.job_queue,
            allowed_extensions=self.settings.ingestion.allowed_extensions,
            max_bytes=self.settings.ingestion.max_upload_bytes,
            locks=self.document_locks,
        )

    @property
    def submit_url(self) -> SubmitUrl:
        """Accept a URL and queue its ingestion."""
        return SubmitUrl(
            documents=self.documents,
            fetcher=self.fetcher,
            queue=self.job_queue,
            locks=self.document_locks,
        )

    @property
    def import_faq_documents(self) -> ImportFaqDocuments:
        """Ingest FAQ documents built from a dataset (scripts/load_hf_datasets.py)."""
        return ImportFaqDocuments(documents=self.documents, ingest=lambda: self.ingest_document)

    @property
    def sql_validator(self) -> SQLValidator:
        """Checks model-written SQL and scopes it to one tenant (row cap = adapter's)."""
        return SQLValidator(row_limit=self.settings.sql.row_limit, timezone=self.settings.sql.tz)

    @property
    def generate_sql(self) -> GenerateSQL:
        """Question -> validated, tenant-scoped query -> rows, with repair attempts."""
        sql = self.settings.sql
        return GenerateSQL(
            llm=self.llm,
            embedder=self.embedder,
            vectors=self.vector_store,
            knowledge=self.knowledge,
            catalog=self.schema_catalog,
            validator=self.sql_validator,
            shop=self.shop,
            clock=self.clock,
            schema_top_k=sql.schema_top_k,
            example_top_k=sql.example_top_k,
            pattern_top_k=sql.pattern_top_k,
            max_retries=sql.max_retries,
            timeout_s=sql.timeout_s,
        )

    @property
    def import_sql_examples(self) -> ImportSqlExamples:
        """Hand-written and gretel few-shot SQL examples (scripts/load_sql_examples.py)."""
        return ImportSqlExamples(
            knowledge=self.knowledge,
            embedder=self.embedder,
            vectors=self.vector_store,
            batch_size=self.settings.embedding.batch_size,
        )

    @property
    def ingestion_handlers(self) -> IngestionHandlers:
        """Background handlers for uploads and URLs."""
        return IngestionHandlers(
            ingest=lambda: self.ingest_document,
            delete=lambda: self.delete_document,
            documents=self.documents,
            files=self.files,
            fetcher=self.fetcher,
        )

    @property
    def schema_catalog(self) -> SchemaCatalog:
        """Table cards: shop schema + admin annotations + the tenant's sample values."""
        return SchemaCatalog(shop=self.shop, annotations=self.schema_annotations)

    @property
    def index_schema(self) -> IndexSchema:
        """Embed the tenant's table cards (kind=schema)."""
        return IndexSchema(
            catalog=self.schema_catalog,
            embedder=self.embedder,
            vectors=self.vector_store,
            locks=self.schema_locks,
        )

    @property
    def annotate_table(self) -> AnnotateTable:
        """Save an admin's table/column descriptions and re-index the card."""
        return AnnotateTable(
            catalog=self.schema_catalog,
            annotations=self.schema_annotations,
            index=self.index_schema,
            vectors=self.vector_store,
        )

    @property
    def create_user(self) -> CreateUser:
        """A new login for an existing tenant (scripts/create_admin.py)."""
        return CreateUser(users=self.users, hasher=self.password_hasher)

    @property
    def set_password(self) -> SetPassword:
        """A new password for a login (scripts/create_admin.py --reset-password)."""
        return SetPassword(
            users=self.users,
            hasher=self.password_hasher,
            refresh_tokens=self.refresh_tokens,
            clock=self.clock,
        )

    @property
    def issue_login(self) -> IssueLogin:
        """A new access and refresh token for a user."""
        return IssueLogin(
            self.access_tokens,
            self.refresh_tokens,
            refresh_lifetime=timedelta(days=self.settings.auth.refresh_token_days),
        )

    @property
    def log_in(self) -> LogIn:
        """E-mail and password in, a login out (POST /auth/login)."""
        return LogIn(
            users=self.users,
            hasher=self.password_hasher,
            refresh_tokens=self.refresh_tokens,
            issue=self.issue_login,
            state=self.login_state,
            clock=self.clock,
        )

    @property
    def refresh_login(self) -> RefreshLogin:
        """Swap a refresh token for a new pair (POST /auth/refresh)."""
        return RefreshLogin(
            users=self.users,
            refresh_tokens=self.refresh_tokens,
            issue=self.issue_login,
            clock=self.clock,
        )

    @property
    def log_out(self) -> LogOut:
        """End a login (POST /auth/logout)."""
        return LogOut(self.refresh_tokens, self.clock)

    @property
    def create_widget_key(self) -> CreateWidgetKey:
        """A new widget key (POST /admin/widget-keys)."""
        return CreateWidgetKey(self.widget_keys, self.clock)

    @property
    def update_widget_key(self) -> UpdateWidgetKey:
        """Change or turn off a widget key (PATCH /admin/widget-keys/{id})."""
        return UpdateWidgetKey(self.widget_keys, self.clock)

    @property
    def start_widget_session(self) -> StartWidgetSession:
        """A visitor token for the widget (POST /widget/sessions)."""
        return StartWidgetSession(
            self.widget_keys,
            self.access_tokens,
            self.clock,
            lifetime=timedelta(minutes=self.settings.auth.widget_token_minutes),
        )

    def register_job_handlers(self) -> None:
        """Register every job kind; each job uses the ports wired at that moment."""
        for kind in self.ingestion_handlers.as_mapping():

            async def run(
                job: IngestionJob, payload: Mapping[str, Any], *, kind: str = kind
            ) -> IngestionJob:
                return await self.ingestion_handlers.as_mapping()[kind](job, payload)

            self.job_queue.register(kind, run)

        async def index_schema(job: IngestionJob, payload: Mapping[str, Any]) -> IngestionJob:
            return await self.index_schema.handle_job(job, payload)

        self.job_queue.register(INDEX_SCHEMA, index_schema)

    async def warm_up(self) -> None:
        """Load the local models by using them once; the first inference is slow as well."""
        text = "warm up"
        await self.embedder.embed_query(text)
        await self.reranker.rerank(text, [RetrievedChunk(id=text, text=text, score=0.0)], 1)

    def start_scheduler(self) -> None:
        """Re-sync every tenant's web pages and shop schema from now on."""
        jobs = self.settings.jobs

        async def ready() -> bool:
            db = await self.app_db_status()
            if db != "ok":  # every job would fail
                log.warning("schedule.skipped", db=db, hint="run: .\\tasks.ps1 migrate")
            return db == "ok"

        async def urls() -> None:
            if await ready():
                await self.resync.all_urls()

        async def schemas() -> None:
            if await ready():
                await self.resync.all_schemas()

        for name, work, interval in (
            ("resync_urls", urls, timedelta(minutes=jobs.url_resync_minutes)),
            ("resync_schema", schemas, timedelta(hours=jobs.schema_resync_hours)),
        ):
            self.scheduler.every(interval, work, name=name, first_after=FIRST_RESYNC_AFTER)
        self.scheduler.start()

    async def recover_jobs(self) -> None:
        """Fail jobs a previous process left unfinished and release their sources."""
        interrupted = await self.job_queue.recover()
        await self.ingestion_handlers.release_sources(interrupted)

    async def aclose(self) -> None:
        """Release resources held by the singletons; running jobs are cancelled first."""
        self.scheduler.stop()
        await self.job_queue.aclose()
        if isinstance(self.fetcher, HttpxWebFetcher):
            await self.fetcher.aclose()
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


def build_access_tokens(settings: Settings) -> JwtAccessTokens:
    """JWT signer from the configured secret, or a random one for this process only."""
    lifetime = timedelta(minutes=settings.auth.access_token_minutes)
    if settings.auth.secret_key is not None:
        return JwtAccessTokens(settings.auth.secret_key.get_secret_value(), lifetime=lifetime)
    # Access tokens then end with the process; refresh tokens are stored, so logins survive.
    log.warning("auth.random_secret", hint="set KBBOT_AUTH__SECRET_KEY")
    return JwtAccessTokens(secrets.token_urlsafe(48), lifetime=lifetime)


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


def use_hf_home(settings: Settings) -> None:
    """Point Hugging Face caches (models, datasets) at ``settings.hf_home``.

    The libraries read ``HF_HOME`` when they are first imported, so call this before
    importing them. An ``HF_HOME`` already set in the environment wins.
    """
    os.environ.setdefault("HF_HOME", str(settings.hf_home))


async def build_container(settings: Settings) -> Container:
    """Wire concrete adapters from ``settings``. Models load lazily on first use."""
    use_hf_home(settings)
    engine = create_engine(settings.db.app_db_url, echo=settings.db.echo)
    sessions = create_session_factory(engine)
    vector_store = SqliteVecStore(settings.vector.sqlite_path, settings.vector.dim)
    await vector_store.initialize()
    jobs = SqlIngestionJobRepository(sessions)
    ingestion = settings.ingestion
    container = Container(
        settings=settings,
        app_db_engine=engine,
        vector_store=vector_store,
        tenants=SqlTenantRepository(sessions),
        documents=SqlDocumentRepository(sessions),
        jobs=jobs,
        conversations=SqlConversationRepository(sessions),
        feedback=SqlFeedbackRepository(sessions),
        insights=SqlInsightsRepository(sessions),
        knowledge=SqlKnowledgeRepository(sessions),
        schema_annotations=SqlSchemaAnnotationRepository(sessions),
        users=SqlUserRepository(sessions),
        refresh_tokens=SqlRefreshTokenRepository(sessions),
        access_tokens=build_access_tokens(settings),
        widget_keys=SqlWidgetKeyRepository(sessions),
        rate_limiter=MemoryRateLimiter(settings.security.rate_rules),
        login_state=LoginState(
            LoginAttempts(
                free_failures=settings.auth.free_login_failures,
                max_wait_seconds=settings.auth.max_login_wait_seconds,
            )
        ),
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
        files=LocalFileStore(ingestion.upload_dir),
        fetcher=HttpxWebFetcher(
            timeout=ingestion.url_timeout,
            max_bytes=ingestion.url_max_bytes,
            allow_private=ingestion.url_allow_private,
        ),
        job_queue=AsyncioJobQueue(jobs, max_concurrency=settings.jobs.max_concurrency),
        shop=SqliteShopDatabase(settings.db.shop_db_path, row_limit=settings.sql.row_limit),
        migration_head=head_revision(ALEMBIC_DIR),
    )
    container.register_job_handlers()
    return container
