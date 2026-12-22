from pathlib import Path

import pytest
from pydantic import ValidationError

from kbbot.core.config import DATA_DIR, Settings


def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    for key in list(os.environ):
        if key.startswith("KBBOT_") or key == "HF_HOME":
            monkeypatch.delenv(key, raising=False)


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_env(monkeypatch)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.llm.provider == "groq"
    assert settings.vector.dim == 1024
    assert settings.embedding.model_name == "BAAI/bge-m3"
    assert settings.hf_home == DATA_DIR / "hf-cache"
    assert settings.llm.api_key is None


def test_nested_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_env(monkeypatch)
    monkeypatch.setenv("KBBOT_LLM__PROVIDER", "ollama")
    monkeypatch.setenv("KBBOT_LLM__API_KEY", "secret-value")
    monkeypatch.setenv("KBBOT_RAG__TOP_K", "12")
    monkeypatch.setenv("KBBOT_APP__CORS_ORIGINS", '["http://a.test","http://b.test"]')
    monkeypatch.setenv("HF_HOME", "E:/models")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.llm.provider == "ollama"
    assert settings.llm.api_key is not None
    assert settings.llm.api_key.get_secret_value() == "secret-value"
    assert "secret-value" not in repr(settings)
    assert settings.rag.top_k == 12
    assert settings.app.cors_origins == ["http://a.test", "http://b.test"]
    assert settings.hf_home == Path("E:/models")


def test_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _clean_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text("KBBOT_EMBEDDING__DEVICE=cpu\nKBBOT_VECTOR__DIM=384\n", encoding="utf-8")

    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]

    assert settings.embedding.device == "cpu"
    assert settings.vector.dim == 384


def test_invalid_values_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_env(monkeypatch)
    monkeypatch.setenv("KBBOT_LLM__PROVIDER", "openai")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_overlap_must_be_smaller_than_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_env(monkeypatch)
    monkeypatch.setenv("KBBOT_RAG__CHUNK_SIZE", "100")
    monkeypatch.setenv("KBBOT_RAG__CHUNK_OVERLAP", "100")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_empty_api_key_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_env(monkeypatch)
    monkeypatch.setenv("KBBOT_LLM__API_KEY", "")
    assert Settings(_env_file=None).llm.api_key is None  # type: ignore[call-arg]


def test_phase2_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_env(monkeypatch)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.sql.row_limit == 200
    assert settings.sql.timeout_s == 5.0
    assert settings.sql.max_retries == 2
    assert (settings.sql.schema_top_k, settings.sql.example_top_k) == (5, 4)
    assert settings.sql.pattern_top_k == 2
    assert settings.sql.timezone == "Asia/Dhaka"
    assert str(settings.sql.tz) == "Asia/Dhaka"
    assert settings.chat.history_messages == 6
    assert settings.chat.max_question_chars == 2000
    assert settings.learning.auto_approve_threshold == 3
    assert settings.jobs.scheduler_enabled is True
    assert settings.rag.rrf_k == 60
    assert settings.ingestion.upload_dir == DATA_DIR / "uploads"
    assert settings.ingestion.max_upload_bytes == 20 * 1024 * 1024


def test_allowed_extensions_are_normalised(monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_env(monkeypatch)
    monkeypatch.setenv("KBBOT_INGESTION__ALLOWED_EXTENSIONS", '["PDF", ".Md"]')
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.ingestion.allowed_extensions == [".pdf", ".md"]


def test_verified_threshold_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_env(monkeypatch)
    monkeypatch.setenv("KBBOT_RAG__VERIFIED_ANSWER_THRESHOLD", "1.5")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_auth_defaults_and_an_empty_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_env(monkeypatch)
    auth = Settings(_env_file=None).auth  # type: ignore[call-arg]
    assert (auth.secret_key, auth.access_token_minutes, auth.refresh_token_days) == (None, 15, 14)
    assert (auth.free_login_failures, auth.max_login_wait_seconds) == (5, 900)
    monkeypatch.setenv("KBBOT_AUTH__SECRET_KEY", "  ")
    assert Settings(_env_file=None).auth.secret_key is None  # type: ignore[call-arg]
    monkeypatch.setenv("KBBOT_AUTH__SECRET_KEY", "k" * 40)
    secret = Settings(_env_file=None).auth.secret_key  # type: ignore[call-arg]
    assert secret is not None
    assert secret.get_secret_value() == "k" * 40
    assert "kkkk" not in repr(Settings(_env_file=None))  # type: ignore[call-arg]
    monkeypatch.setenv("KBBOT_AUTH__ACCESS_TOKEN_MINUTES", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]
