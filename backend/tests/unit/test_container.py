from kbbot.core.config import LLMSettings, RagSettings, Settings
from kbbot.core.container import build_container, build_llm, build_reranker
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
    finally:
        await container.aclose()
