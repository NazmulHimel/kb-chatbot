"""The real API for the browser tests in ``frontend/e2e``: fresh databases, fake models.

Run from ``backend``: ``.venv\\Scripts\\python.exe -m tests.e2e_server --port 8020``.
Playwright starts it by itself (``frontend/playwright.config.ts``).

Everything is real except the models: the embedder hashes words (no download), there is no
reranker, and the language model is scripted. The router always picks the documents; the
answer cites the first source. A question with :data:`SLOW` in it gets a long answer that
arrives slowly, so that it can be stopped. The FAQ has two entries (returns, payment). An
answer and a query that does not run wait for review; the shop database is tiny. The
browser tests log in as :data:`E2E_EMAIL`, a chat user of the ``demo`` shop, or
:data:`E2E_ADMIN_EMAIL`, and embed the
widget with :data:`E2E_WIDGET_KEY`, which allows only :data:`E2E_WIDGET_SITE`.
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import tempfile
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from kbbot.application.chat.router import RouteChoice
from kbbot.application.ingestion.faq import build_faq_documents
from kbbot.core.config import (
    AppSettings,
    DatabaseSettings,
    EmbeddingSettings,
    IngestionSettings,
    JobSettings,
    RagSettings,
    SecuritySettings,
    Settings,
    VectorSettings,
)
from kbbot.core.container import Container
from kbbot.core.errors import LLMUnavailable
from kbbot.domain.models import (
    LLMMessage,
    Route,
    SQLExample,
    UsageCollector,
    UserRole,
    VerifiedAnswer,
    WidgetKey,
)
from kbbot.domain.ports import StructuredT
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from kbbot.main import create_app
from tests.fakes import FakeEmbedder, FakeLLM
from tests.helpers import migrate

SLOW = "in detail"
E2E_EMAIL = "e2e@example.com"
E2E_ADMIN_EMAIL = "e2e-admin@example.com"  # the same password
# Only in the fresh databases of the browser tests; the tests in frontend/e2e type it.
E2E_PASSWORD = "e2e only, not a secret"
E2E_WIDGET_KEY = "wk_e2e_demo_widget_key"
E2E_WIDGET_SITE = "http://localhost:3299"
ANSWER = "You can return an item within 7 days of delivery [1]."
FAQ_ROWS = [
    {
        "intent": "return_item",
        "category": "REFUND",
        "instruction": "How can I return an item?",
        "response": "You can return an item within 7 days of delivery. Bring the receipt.",
    },
    {
        "intent": "payment_methods",
        "category": "PAYMENT",
        "instruction": "Which payment methods can I use?",
        "response": "We accept cards, bKash and cash on delivery.",
    },
]


class ScriptedLLM(FakeLLM):
    """Answers every question the same way, without a provider."""

    def __init__(self) -> None:
        super().__init__(model="e2e-scripted")

    async def complete_json(
        self,
        messages: Sequence[LLMMessage],
        schema: type[StructuredT],
        *,
        temperature: float | None = None,
        usage: UsageCollector | None = None,
    ) -> StructuredT:
        if schema is RouteChoice:
            return schema.model_validate({"route": Route.RAG, "reason": "e2e"})
        # Rewriting follow-ups: the chat then uses the question as it was asked.
        raise LLMUnavailable("The browser tests do not rewrite questions")

    async def stream(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        usage: UsageCollector | None = None,
    ) -> AsyncIterator[str]:
        slow = SLOW in messages[-1].content
        words = [f"Part {n} of a long answer." for n in range(300)] if slow else ANSWER.split()
        for i, word in enumerate(words):
            yield word if i == 0 else f" {word}"
            await asyncio.sleep(0.1 if slow else 0.02)


def e2e_settings(folder: Path) -> Settings:
    return Settings(
        _env_file=None,
        app=AppSettings(log_json=False, log_level="WARNING"),
        db=DatabaseSettings(
            app_db_url=f"sqlite+aiosqlite:///{(folder / 'app.db').as_posix()}",
            shop_db_path=folder / "shop.db",
        ),
        vector=VectorSettings(sqlite_path=folder / "vectors.db"),
        ingestion=IngestionSettings(upload_dir=folder / "uploads"),
        embedding=EmbeddingSettings(preload=False),
        rag=RagSettings(use_reranker=False),
        jobs=JobSettings(scheduler_enabled=False),
        # Every browser test logs in, all from one address.
        security=SecuritySettings(login_rate_limit="100/minute"),
        hf_home=folder / "hf-cache",
    )


def e2e_app(settings: Settings) -> FastAPI:
    """The app, with fake models swapped in, and the FAQ and the user there before the first
    request."""
    app = create_app(settings)
    lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def with_fakes(app: FastAPI) -> AsyncIterator[None]:
        async with lifespan(app):
            container: Container = app.state.container
            container.embedder = FakeEmbedder(dimension=settings.vector.dim)
            container.llm = ScriptedLLM()
            await container.import_faq_documents.execute(
                "demo", dataset="e2e", faqs=build_faq_documents(FAQ_ROWS)
            )
            await container.create_user.execute("demo", E2E_EMAIL, E2E_PASSWORD, role=UserRole.USER)
            await container.create_user.execute(
                "demo", E2E_ADMIN_EMAIL, E2E_PASSWORD, role=UserRole.ADMIN
            )
            await container.knowledge.save_verified_answer(
                VerifiedAnswer(
                    tenant_id="demo", question="Do you wrap gifts?", answer="No.", approvals=1
                )
            )
            await container.knowledge.save_sql_example(
                SQLExample(
                    tenant_id="demo", question="How many orders?", sql="SELECT nope FROM orders"
                )
            )
            now = container.clock.now()
            await container.widget_keys.add(
                WidgetKey(
                    tenant_id="demo",
                    name="Browser tests",
                    allowed_origins=(E2E_WIDGET_SITE,),
                    public_key=E2E_WIDGET_KEY,
                    created_at=now,
                    updated_at=now,
                )
            )
            yield

    app.router.lifespan_context = with_fakes
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8020)
    args = parser.parse_args()
    # One folder per port, emptied at the start: Playwright ends the server without cleanup.
    folder = Path(tempfile.gettempdir()) / f"kbbot-e2e-{args.port}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    settings = e2e_settings(folder)
    migrate(settings.db.app_db_url)
    seed_shop_database(
        settings.db.shop_db_path, tenants={"demo": Volumes(5, 5, 10)}, today=date(2026, 12, 20)
    )
    uvicorn.run(e2e_app(settings), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
