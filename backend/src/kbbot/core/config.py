"""Application settings loaded from environment variables and ``.env`` files.

Variables use the ``KBBOT_`` prefix and ``__`` between group and field, for example
``KBBOT_LLM__API_KEY``. ``HF_HOME`` is read without a prefix because the Hugging Face
libraries use the same variable.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import limits
from pydantic import AliasChoices, BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[3]
PROJECT_ROOT = BACKEND_DIR.parent
DATA_DIR = PROJECT_ROOT / "data"


def _sqlite_url(path: Path, *, driver: str = "aiosqlite") -> str:
    return f"sqlite+{driver}:///{path.as_posix()}"


class AppSettings(BaseModel):
    """General application behaviour."""

    name: str = "KB Chatbot"
    env: Literal["development", "test", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"
    log_json: bool = True
    # Sites whose pages may call the API from the browser directly. Empty: none, which is right
    # as long as the browser only talks to the Next.js site, which calls the API from its server.
    cors_origins: list[str] = Field(default_factory=list)


class DatabaseSettings(BaseModel):
    """Relational databases: the app's own database and the read-only shop database."""

    app_db_url: str = _sqlite_url(DATA_DIR / "app.db")
    shop_db_path: Path = DATA_DIR / "shop.db"
    echo: bool = False


class VectorSettings(BaseModel):
    """sqlite-vec vector store."""

    sqlite_path: Path = DATA_DIR / "vectors.db"
    dim: int = Field(default=1024, gt=0)


class LLMSettings(BaseModel):
    """Chat model provider (OpenAI-compatible API) and optional fallback."""

    provider: Literal["groq", "ollama"] = "groq"
    model: str = "openai/gpt-oss-120b"
    base_url: str = "https://api.groq.com/openai/v1"
    api_key: SecretStr | None = None
    timeout: float = Field(default=30.0, gt=0)
    max_retries: int = Field(default=3, ge=0)
    temperature: float = Field(default=0.1, ge=0, le=2)
    fallback_enabled: bool = False
    fallback_model: str = "qwen2.5:7b-instruct"
    fallback_base_url: str = "http://localhost:11434/v1"

    @field_validator("api_key", mode="before")
    @classmethod
    def _empty_key_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value


class EmbeddingSettings(BaseModel):
    """Local sentence-transformers embedding model."""

    model_name: str = "BAAI/bge-m3"
    device: Literal["auto", "cpu", "cuda"] = "auto"
    batch_size: int = Field(default=16, gt=0)
    query_cache_size: int = Field(default=1024, ge=0)
    # Load the local models in the background at startup, not with the first question.
    preload: bool = True


class RagSettings(BaseModel):
    """Chunking, retrieval and re-ranking."""

    chunk_size: int = Field(default=512, gt=0)
    chunk_overlap: int = Field(default=64, ge=0)
    top_k: int = Field(default=30, gt=0)
    rerank_top_n: int = Field(default=5, gt=0)
    use_reranker: bool = False
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    rrf_k: int = Field(default=60, gt=0)
    verified_answer_threshold: float = Field(default=0.85, ge=0, le=1)

    @model_validator(mode="after")
    def _overlap_smaller_than_chunk(self) -> RagSettings:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("rag.chunk_overlap must be smaller than rag.chunk_size")
        return self


class IngestionSettings(BaseModel):
    """File uploads and URL fetching."""

    upload_dir: Path = DATA_DIR / "uploads"
    max_upload_mb: int = Field(default=20, gt=0)
    allowed_extensions: list[str] = Field(
        default_factory=lambda: [".pdf", ".docx", ".html", ".htm", ".md", ".txt", ".csv"]
    )
    url_timeout: float = Field(default=20.0, gt=0)
    url_max_bytes: int = Field(default=5_000_000, gt=0)
    # Allow URLs on private/loopback networks (an intranet wiki). Off: protects against SSRF.
    url_allow_private: bool = False
    # Use docling for PDF/DOCX when the "ml" extra is installed (falls back to pypdf/python-docx).
    use_docling: bool = True

    @field_validator("allowed_extensions")
    @classmethod
    def _normalise_extensions(cls, value: list[str]) -> list[str]:
        return [ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in value]

    @property
    def max_upload_bytes(self) -> int:
        """Upload size limit in bytes."""
        return self.max_upload_mb * 1024 * 1024


class SQLSettings(BaseModel):
    """Text-to-SQL limits."""

    row_limit: int = Field(default=200, gt=0)
    timeout_s: float = Field(default=5.0, gt=0)
    max_retries: int = Field(default=2, ge=0)
    # What the SQL prompt shows: the best-matching table cards (plus the tables they join to),
    # approved examples of the tenant, and query patterns over other schemas (gretel).
    schema_top_k: int = Field(default=5, gt=0)
    example_top_k: int = Field(default=4, ge=0)
    pattern_top_k: int = Field(default=2, ge=0)
    # The shop's local time zone: its timestamps are local, and "today" in a question means
    # the shop's today. SQLite's own 'now' is UTC, so the validator binds this time instead.
    timezone: str = "Asia/Dhaka"

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown time zone {value!r} (use an IANA name)") from exc
        return value

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


class ChatSettings(BaseModel):
    """Answer generation."""

    history_messages: int = Field(default=6, ge=0)
    max_question_chars: int = Field(default=2000, gt=0)
    max_answer_tokens: int = Field(default=1024, gt=0)


class LearningSettings(BaseModel):
    """Self-updating knowledge base."""

    # Up-votes minus down-votes of different users for one question; 0 = only admins approve.
    auto_approve_threshold: int = Field(default=3, ge=0)
    gap_window_days: int = Field(default=7, gt=0)
    # Chosen with bge-m3 on English and Bangla shop questions: 0.8 hardly groups anything,
    # below 0.65 different topics run together.
    gap_similarity: float = Field(default=0.7, ge=0, le=1)


class JobSettings(BaseModel):
    """Background jobs and the re-sync scheduler."""

    max_concurrency: int = Field(default=2, gt=0)
    # Checks web pages and the shop schema by itself, first a minute after the start.
    scheduler_enabled: bool = True
    url_resync_minutes: int = Field(default=60, gt=0)
    schema_resync_hours: int = Field(default=24, gt=0)


class AuthSettings(BaseModel):
    """Logins: signed access tokens and stored refresh tokens."""

    # Signs the access tokens. Without one, a random key is made at every start: everyone
    # then needs a new access token, which the stored refresh token gets them.
    secret_key: SecretStr | None = None
    access_token_minutes: int = Field(default=15, gt=0)
    refresh_token_days: int = Field(default=14, gt=0)
    # Wrong passwords for one e-mail before each further try has to wait (1 s, 2 s, 4 s ...).
    free_login_failures: int = Field(default=5, gt=0)
    max_login_wait_seconds: int = Field(default=900, gt=0)
    # Visitor tokens of the embedded widget; it asks for a new one with its key when it ends.
    widget_token_minutes: int = Field(default=30, gt=0)

    @field_validator("secret_key", mode="before")
    @classmethod
    def _empty_key_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value


class RateRule(StrEnum):
    """The rate limits, by what they count."""

    API = "api"  # every call, per user or visitor
    CHAT = "chat"  # questions, per user or visitor
    TENANT_CHAT = "tenant_chat"  # questions, per tenant
    LOGIN = "login"  # login attempts, per client address
    WIDGET_SESSION = "widget_session"  # visitor tokens, per widget key and client address
    WIDGET_KEY = "widget_key"  # visitor tokens, per widget key


class SecuritySettings(BaseModel):
    """Rate limits and request sizes.

    A rate limit is "<count>/<period>", such as ``20/minute`` or ``1000/day``, counted over a
    moving window. The counters live in this process's memory (design decision 6).
    """

    # Every API call of one user or widget visitor.
    rate_limit: str = "120/minute"
    # Questions of one user or visitor, and of one tenant together (the LLM quota is shared).
    chat_rate_limit: str = "20/minute"
    tenant_chat_rate_limit: str = "200/minute"
    # Login attempts from one client address (wrong passwords for one e-mail wait as well).
    login_rate_limit: str = "10/minute"
    # Visitor tokens for one widget key from one client address, and for the key altogether.
    widget_session_rate_limit: str = "10/minute"
    widget_key_rate_limit: str = "600/minute"
    # Request bodies; uploads may be ``ingestion.max_upload_mb`` instead.
    max_body_kb: int = Field(default=1024, gt=0)

    @field_validator(
        "rate_limit",
        "chat_rate_limit",
        "tenant_chat_rate_limit",
        "login_rate_limit",
        "widget_session_rate_limit",
        "widget_key_rate_limit",
    )
    @classmethod
    def _is_a_limit(cls, value: str) -> str:
        try:
            limits.parse(value)
        except ValueError as exc:
            raise ValueError(f"{value!r} is not a rate limit such as 20/minute") from exc
        return value

    @property
    def max_body_bytes(self) -> int:
        return self.max_body_kb * 1024

    @property
    def rate_rules(self) -> dict[str, str]:
        return {
            RateRule.API: self.rate_limit,
            RateRule.CHAT: self.chat_rate_limit,
            RateRule.TENANT_CHAT: self.tenant_chat_rate_limit,
            RateRule.LOGIN: self.login_rate_limit,
            RateRule.WIDGET_SESSION: self.widget_session_rate_limit,
            RateRule.WIDGET_KEY: self.widget_key_rate_limit,
        }


class Settings(BaseSettings):
    """Root settings object. Build it once with :func:`get_settings`."""

    model_config = SettingsConfigDict(
        env_prefix="KBBOT_",
        env_nested_delimiter="__",
        env_file=(PROJECT_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app: AppSettings = Field(default_factory=AppSettings)
    db: DatabaseSettings = Field(default_factory=DatabaseSettings)
    vector: VectorSettings = Field(default_factory=VectorSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    rag: RagSettings = Field(default_factory=RagSettings)
    ingestion: IngestionSettings = Field(default_factory=IngestionSettings)
    sql: SQLSettings = Field(default_factory=SQLSettings)
    chat: ChatSettings = Field(default_factory=ChatSettings)
    learning: LearningSettings = Field(default_factory=LearningSettings)
    jobs: JobSettings = Field(default_factory=JobSettings)
    auth: AuthSettings = Field(default_factory=AuthSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    hf_home: Path = Field(
        default=DATA_DIR / "hf-cache",
        validation_alias=AliasChoices("HF_HOME", "KBBOT_HF_HOME"),
    )


MIN_SECRET_CHARS = 32


def production_problems(settings: Settings) -> list[str]:
    """What keeps these settings from running in production; empty outside production."""
    if settings.app.env != "production":
        return []
    problems = []
    secret = settings.auth.secret_key
    if secret is None or len(secret.get_secret_value()) < MIN_SECRET_CHARS:
        problems.append(
            f"KBBOT_AUTH__SECRET_KEY needs at least {MIN_SECRET_CHARS} random characters"
        )
    if settings.llm.provider == "groq" and settings.llm.api_key is None:
        problems.append("KBBOT_LLM__API_KEY is missing")
    if settings.app.debug:
        problems.append("KBBOT_APP__DEBUG must be off")
    if "*" in settings.app.cors_origins:
        problems.append("KBBOT_APP__CORS_ORIGINS must name sites, not *")
    return problems


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings (cached)."""
    return Settings()
