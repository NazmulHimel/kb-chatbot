"""Ports for the shop database, parsing, chunking, jobs and time."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Protocol

from kbbot.domain.models import (
    FetchedResource,
    IngestionJob,
    ParsedDocument,
    Principal,
    SQLResult,
    TableSchema,
    TextChunk,
)


class ShopDatabasePort(Protocol):
    """Read-only access to the tenant's business database."""

    async def get_schema(self) -> list[TableSchema]:
        """Describe every table the bot may query."""
        ...

    async def execute_readonly(
        self, sql: str, *, params: Mapping[str, Any] | None = None, timeout_s: float = 5.0
    ) -> SQLResult:
        """Run a validated SELECT on a read-only connection.

        ``params`` binds named placeholders (``:tenant_id``). Failures and timeouts raise
        ``SQLExecutionFailed``; a missing database raises ``ServiceUnavailable``.
        """
        ...


class ParserPort(Protocol):
    """Converts a file or page into clean Markdown."""

    def supports(self, filename: str, content_type: str | None = None) -> bool:
        """True if this parser can read the given file."""
        ...

    async def parse(
        self, data: bytes, filename: str, content_type: str | None = None
    ) -> ParsedDocument:
        """Parse raw bytes; ``content_type`` helps when ``filename`` has no extension (URLs)."""
        ...


class ChunkerPort(Protocol):
    """Splits a parsed document into retrievable chunks."""

    def chunk(self, document: ParsedDocument) -> list[TextChunk]:
        """Return chunks in reading order."""
        ...


JobHandler = Callable[[IngestionJob, Mapping[str, Any]], Awaitable[IngestionJob]]


class JobQueuePort(Protocol):
    """Runs ingestion work in the background so HTTP requests return quickly."""

    async def enqueue(
        self,
        *,
        tenant_id: str,
        kind: str,
        payload: Mapping[str, Any],
        source_id: str | None = None,
    ) -> IngestionJob:
        """Queue a job of a registered ``kind`` and return it (status queued)."""
        ...

    async def get(self, tenant_id: str, job_id: str) -> IngestionJob | None:
        """Current state of a job."""
        ...


class WebFetcherPort(Protocol):
    """Downloads public web pages for ingestion (never internal addresses)."""

    async def check(self, url: str) -> str:
        """Validate ``url`` (scheme, public address) and return it normalised.

        Raises ``ValidationFailed`` for a URL that may not be fetched.
        """
        ...

    async def fetch(self, url: str) -> FetchedResource:
        """Download ``url`` within the size and time limits.

        Raises ``NotFound`` for HTTP 404/410, ``ValidationFailed`` for a forbidden URL or a too
        large body, and ``FetchFailed`` for network errors and other HTTP errors.
        """
        ...


class FileStorePort(Protocol):
    """Stores uploaded files under slash-separated relative keys (``tenant/source/file``)."""

    async def save(self, key: str, data: bytes) -> None:
        """Write (or replace) the file at ``key``."""
        ...

    async def read(self, key: str) -> bytes:
        """Read the file at ``key``; ``NotFound`` if it does not exist."""
        ...

    async def delete(self, key: str) -> None:
        """Remove the file at ``key`` if it exists."""
        ...


class ClockPort(Protocol):
    """Source of the current time (replaceable in tests)."""

    def now(self) -> datetime:
        """Timezone-aware current time."""
        ...


class PasswordHasherPort(Protocol):
    """One-way password hashes. Slow on purpose, so both async methods run off the event loop."""

    async def hash(self, password: str) -> str:
        """A new salted hash of ``password``."""
        ...

    async def verify(self, password_hash: str, password: str) -> bool:
        """Whether ``password`` matches; False also for a damaged or foreign hash."""
        ...

    def needs_rehash(self, password_hash: str) -> bool:
        """Whether the hash was made with weaker settings than the current ones."""
        ...


class RateLimiterPort(Protocol):
    """Counts requests per rule and key; refuses those over the rule's limit."""

    def hit(self, rule: str, key: str) -> None:
        """Count one request. ``RateLimited`` (with the seconds to wait) when over the limit.

        ``rule`` names a configured limit, such as ``chat``; ``key`` says whose requests are
        counted together, such as a user or a client address.
        """
        ...


class AccessTokenPort(Protocol):
    """Short-lived signed tokens that name the caller."""

    @property
    def lifetime(self) -> timedelta:
        """How long a token is valid."""
        ...

    def issue(
        self, principal: Principal, now: datetime, *, lifetime: timedelta | None = None
    ) -> str:
        """A token for ``principal`` that expires after ``lifetime``, by default the
        configured time."""
        ...

    def read(self, token: str, now: datetime) -> Principal:
        """The caller a valid token names; ``Unauthenticated`` for anything else."""
        ...
