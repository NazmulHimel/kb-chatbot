"""The bot as the app wires it, over the evaluation's own documents, shop data and time.

Everything is built in a folder of its own, never in ``data/``. The settings are the user's
(``.env``), so models and search settings are the ones that are used; only the databases, the
clock and the connection to the language model are replaced.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kbbot.application.chat.events import Done, Error, Meta, SqlBlock, Token
from kbbot.application.ingestion.ingest_document import IngestRequest
from kbbot.core.config import DatabaseSettings, Settings
from kbbot.core.container import Container, build_container
from kbbot.domain.models import Route, Source, SourceType
from kbbot.domain.ports import EmbedderPort, LLMPort
from kbbot.infrastructure.shop.examples import SHOP_EXAMPLES
from tests.eval.dataset import NOW, TENANT, EvalQuestion, load_knowledge, seed_eval_shop
from tests.helpers import migrate


class FixedTime:
    """The bot's clock stands at :data:`NOW`."""

    def now(self) -> Any:
        return NOW


@dataclass(slots=True, kw_only=True)
class Answer:
    """What the bot did with one question."""

    text: str = ""
    answered: bool = False
    route: Route | None = None
    error: str | None = None
    sql: str | None = None
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    passages: list[str] = field(default_factory=list)
    #: Of the saved message: rewritten question, times, tokens, why no query came out, ...
    details: dict[str, Any] = field(default_factory=dict)


def eval_settings(settings: Settings, folder: Path) -> Settings:
    """``settings`` with every file in ``folder``."""
    return settings.model_copy(
        update={
            "db": DatabaseSettings(
                app_db_url=f"sqlite+aiosqlite:///{(folder / 'app.db').as_posix()}",
                shop_db_path=folder / "shop.db",
            ),
            "vector": settings.vector.model_copy(update={"sqlite_path": folder / "vectors.db"}),
            "ingestion": settings.ingestion.model_copy(update={"upload_dir": folder / "uploads"}),
        }
    )


@asynccontextmanager
async def open_world(
    settings: Settings, folder: Path, *, llm: LLMPort, embedder: EmbedderPort | None = None
) -> AsyncIterator[Container]:
    """The bot, ready to answer. ``folder`` must be empty."""
    if await asyncio.to_thread(lambda: any(folder.iterdir())):
        raise ValueError(f"{folder} is not empty")
    own = eval_settings(settings, folder)
    await asyncio.to_thread(seed_eval_shop, own.db.shop_db_path)
    await asyncio.to_thread(migrate, own.db.app_db_url)
    container = await build_container(own)
    try:
        container.llm = llm
        container.clock = FixedTime()
        if embedder is not None:
            container.embedder = embedder
        source = Source(tenant_id=TENANT, type=SourceType.UPLOAD, name="Evaluation")
        await container.documents.save_source(source)
        for name, text in load_knowledge().items():
            await container.ingest_document.execute(
                IngestRequest(
                    tenant_id=TENANT,
                    source_id=source.id,
                    uri=name,
                    filename=name,
                    data=text.encode(),
                )
            )
        await container.index_schema.execute(TENANT)
        await container.import_sql_examples.execute(TENANT, seeds=SHOP_EXAMPLES)
        yield container
    finally:
        await container.aclose()


async def ask(container: Container, text: str, conversation_id: str | None) -> tuple[str, Answer]:
    """One message; returns the id of its conversation too."""
    answer = Answer()
    message_id = ""
    async for event in container.answer_question.execute(
        TENANT, text, conversation_id=conversation_id
    ):
        match event:
            case Meta():
                conversation_id, message_id = event.conversation_id, event.message_id
                answer.route = event.route
            case Token():
                answer.text += event.text
            case SqlBlock():
                answer.sql, answer.columns, answer.rows = event.sql, event.columns, event.rows
            case Done():
                answer.answered = event.answered
            case Error():
                answer.error = event.code
    saved = await container.conversations.get_message(TENANT, message_id)
    if saved is not None:
        answer.details = dict(saved.metadata)
        chunks = await container.documents.get_chunks(TENANT, saved.metadata.get("chunk_ids", ()))
        answer.passages = [c.text for c in chunks]
    if conversation_id is None:
        raise RuntimeError("The bot sent no Meta event")
    return conversation_id, answer


def evidence_found(question: EvalQuestion, passages: list[str]) -> bool:
    """True if every sentence the answer needs is in a passage the bot was given."""
    return all(any(quote in passage for passage in passages) for quote in question.evidence)
