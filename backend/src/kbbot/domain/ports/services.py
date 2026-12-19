"""Ports for the shop database, parsing, chunking, jobs and time."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Any, Protocol

from kbbot.domain.models import IngestionJob, ParsedDocument, SQLResult, TableSchema, TextChunk


class ShopDatabasePort(Protocol):
    """Read-only access to the tenant's business database."""

    async def get_schema(self) -> list[TableSchema]:
        """Describe every table the bot may query."""
        ...

    async def execute_readonly(self, sql: str, *, timeout_s: float = 5.0) -> SQLResult:
        """Run a validated SELECT on a read-only connection."""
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


class ClockPort(Protocol):
    """Source of the current time (replaceable in tests)."""

    def now(self) -> datetime:
        """Timezone-aware current time."""
        ...
