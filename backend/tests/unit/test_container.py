import sys

import pytest

from kbbot.application.chat.answer_question import AnswerQuestion
from kbbot.application.chat.rewrite import RewriteQuestion
from kbbot.application.chat.router import RouteQuestion
from kbbot.application.sql.generate_sql import GenerateSQL
from kbbot.core.config import LLMSettings, RagSettings, Settings
from kbbot.core.container import build_container, build_llm, build_reranker
from kbbot.infrastructure.clock import SystemClock
from kbbot.infrastructure.embedding.bge_m3 import BgeM3Embedder
from kbbot.infrastructure.llm.fallback import FallbackLLM
from kbbot.infrastructure.llm.openai_compatible import OpenAICompatibleLLM
from kbbot.infrastructure.rerank.bge_reranker import BgeReranker, NoOpReranker


def test_llm_without_fallback_is_plain_adapter(settings: Settings) -> None:
    llm = build_llm(settings)
    assert isinstance(llm, OpenAICompatibleLLM)
    assert llm.model_name == settings.llm.model


def test_llm_with_fallback_enabled(settings: Settings) -> None:
    configured = settings.model_copy(
        update={"llm": LLMSettings(fallback_enabled=True, api_key="k")}  # type: ignore[arg-type]
    )
    assert isinstance(build_llm(configured), FallbackLLM)


def test_reranker_feature_flag(settings: Settings) -> None:
    assert isinstance(build_reranker(settings), NoOpReranker)
    flagged = settings.model_copy(update={"rag": RagSettings(use_reranker=True)})
    assert isinstance(build_reranker(flagged), BgeReranker)


async def test_container_does_not_load_models_at_startup(settings: Settings) -> None:
    container = await build_container(settings)
    try:
        assert isinstance(container.embedder, BgeM3Embedder)
        assert not container.embedder.loaded
        assert container.embedder.dimension == settings.vector.dim
        assert await container.app_db_ok()
        assert container.migration_head is not None
        assert await container.app_db_status() == "outdated"  # temp DB is not migrated
        assert container.sql_validator.row_limit == settings.sql.row_limit
        assert isinstance(container.generate_sql, GenerateSQL)
        assert container.guardrails.max_chars == settings.chat.max_question_chars
        assert isinstance(container.rewrite_question, RewriteQuestion)
        assert isinstance(container.route_question, RouteQuestion)
        assert isinstance(container.answer_question, AnswerQuestion)
        assert isinstance(container.clock, SystemClock)
        assert container.clock.now().tzinfo is not None
    finally:
        await container.aclose()


def test_parser_uses_docling_only_when_installed_and_enabled(settings: Settings) -> None:
    from kbbot.core.config import IngestionSettings
    from kbbot.core.container import build_parser
    from kbbot.infrastructure.parsing.fallback import FallbackParser
    from kbbot.infrastructure.parsing.pdf_parser import PypdfParser
    from kbbot.infrastructure.parsing.registry import ParserRegistry

    disabled = settings.model_copy(update={"ingestion": IngestionSettings(use_docling=False)})
    cases = {
        "not installed": (build_parser(settings, docling_installed=False), PypdfParser),
        "installed": (build_parser(settings, docling_installed=True), FallbackParser),
        "disabled": (build_parser(disabled, docling_installed=True), PypdfParser),
    }
    for name, (parser, expected_pdf_parser) in cases.items():
        assert isinstance(parser, ParserRegistry), name
        assert type(parser._parsers[0]) is expected_pdf_parser, name


async def test_pdf_still_parses_when_docling_fails(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kbbot.core.container import build_parser
    from tests.documents import make_pdf

    # Make the docling import fail at parse time, installed or not (a real run would download
    # its layout models): the FallbackParser must hand the file to pypdf.
    for name in [m for m in sys.modules if m.startswith("docling.")]:
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.setitem(sys.modules, "docling", None)
    parser = build_parser(settings, docling_installed=True)
    document = await parser.parse(make_pdf([["Cash on delivery"]]), "cod.pdf")
    assert document.metadata["parser"] == "pypdf"
    assert "Cash on delivery" in document.markdown
