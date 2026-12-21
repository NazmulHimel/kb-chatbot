"""The local models are loaded in the background when the app starts."""

import asyncio

import httpx
import pytest
import structlog

from kbbot import main
from kbbot.core.config import EmbeddingSettings, Settings
from kbbot.core.container import Container, build_container
from kbbot.core.errors import ServiceUnavailable
from kbbot.main import create_app
from tests.fakes import FakeEmbedder


class SlowEmbedder(FakeEmbedder):
    """Loads until ``release`` is set, or fails with ``error``."""

    def __init__(self, error: Exception | None = None) -> None:
        super().__init__(dimension=1024)
        self.error = error
        self.started, self.release = asyncio.Event(), asyncio.Event()

    async def embed_query(self, text: str) -> list[float]:
        self.started.set()
        if self.error is not None:
            raise self.error
        await self.release.wait()
        return await super().embed_query(text)


def use(monkeypatch: pytest.MonkeyPatch, embedder: FakeEmbedder) -> None:
    async def build(settings: Settings) -> Container:
        container = await build_container(settings)
        container.embedder = embedder
        return container

    monkeypatch.setattr(main, "build_container", build)


def preloading(settings: Settings) -> Settings:
    return settings.model_copy(update={"embedding": EmbeddingSettings(preload=True)})


async def test_requests_are_served_while_the_models_load(
    migrated_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    embedder = SlowEmbedder()
    use(monkeypatch, embedder)
    app = create_app(preloading(migrated_settings))
    async with asyncio.timeout(10), app.router.lifespan_context(app):
        await embedder.started.wait()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/api/v1/health")).status_code == 200
        assert embedder.calls == 0
        embedder.release.set()
        await asyncio.sleep(0.01)
        assert embedder.calls == 1


async def test_stopping_does_not_wait_for_the_models(
    migrated_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    embedder = SlowEmbedder()  # never released
    use(monkeypatch, embedder)
    app = create_app(preloading(migrated_settings))
    async with asyncio.timeout(10), app.router.lifespan_context(app):
        await embedder.started.wait()


@pytest.mark.parametrize("error", [ServiceUnavailable("Run install-ml"), OSError("offline")])
async def test_the_app_runs_without_the_models(
    migrated_settings: Settings, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    log = structlog.testing.CapturingLogger()
    monkeypatch.setattr(main, "log", log)
    embedder = SlowEmbedder(error)
    use(monkeypatch, embedder)
    app = create_app(preloading(migrated_settings))
    async with asyncio.timeout(10), app.router.lifespan_context(app):
        await embedder.started.wait()
        await asyncio.sleep(0)  # the task goes on and logs
        assert "models.not_loaded" in [call.args[0] for call in log.calls]


async def test_preloading_can_be_turned_off(
    migrated_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    embedder = SlowEmbedder()
    use(monkeypatch, embedder)
    app = create_app(migrated_settings)
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.05)
        assert not embedder.started.is_set()
