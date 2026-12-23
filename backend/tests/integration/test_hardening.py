"""Hardening with the real app: rate limits, body sizes, headers, CORS and production checks."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import httpx2 as httpx  # what this TestClient returns
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from kbbot.api.middleware import API_POLICY
from kbbot.core.config import Settings
from kbbot.core.container import Container
from kbbot.domain.models import Tenant
from kbbot.infrastructure.shop.seed import Volumes, seed_shop_database
from kbbot.main import UPLOAD_PATH, ConfigurationError, create_app
from tests.fakes import FakeEmbedder, FakeLLM
from tests.helpers import NO_RATE_LIMITS, bearer, sign_in

CHAT = "/api/v1/chat"
LOGIN = "/api/v1/auth/login"
SESSIONS = "/api/v1/widget/sessions"
KEYS = "/api/v1/admin/widget-keys"
SITE = "https://shop.example"
COUNT = json.dumps({"sql": "SELECT COUNT(*) AS n FROM orders"})
HERE, THERE = ("203.0.113.1", 40000), ("203.0.113.2", 40000)


def container_of(client: TestClient) -> Container:
    return client.app.state.container  # type: ignore[attr-defined,no-any-return]


def configured(settings: Settings, tmp_path: Path, **security: Any) -> Settings:
    """``settings`` with a seeded two-tenant shop and these security settings."""
    shop = tmp_path / "hardening-shop.db"
    if not shop.exists():
        volumes = {"demo": Volumes(10, 10, 40), "acme": Volumes(5, 5, 10)}
        seed_shop_database(shop, tenants=volumes, today=date(2026, 12, 20))
    db = settings.db.model_copy(update={"shop_db_path": shop})
    limits = NO_RATE_LIMITS.model_copy(update=security)
    return settings.model_copy(update={"db": db, "security": limits})


@pytest.fixture
def app_for(migrated_settings: Settings, tmp_path: Path) -> Iterator[Any]:
    """``app_for(**security)``: a started app (as an admin of demo) with these settings."""
    clients: list[TestClient] = []

    def start(**security: Any) -> TestClient:
        settings = configured(migrated_settings, tmp_path, **security)
        client = TestClient(create_app(settings), client=HERE).__enter__()
        clients.append(client)
        container = container_of(client)
        container.embedder = FakeEmbedder(dimension=settings.vector.dim)
        client.portal.call(container.tenants.add, Tenant(id="acme", name="Acme"))  # type: ignore[union-attr]
        return sign_in(client)

    yield start
    for client in clients:
        client.__exit__(None, None, None)


def from_elsewhere(client: TestClient) -> TestClient:
    """Another client address for the same running app (its lifespan is already started)."""
    return TestClient(client.app, client=THERE)


def assert_limited(response: httpx.Response) -> None:
    assert response.status_code == 429, response.text
    assert 1 <= int(response.headers["retry-after"]) <= 60
    body = response.json()
    assert body["type"] == "urn:kbbot:problem:rate-limited"
    assert body["detail"] == "Too many requests. Please wait a moment and try again."


# --------------------------------------------------------------------------- rate limits


def test_questions_are_limited_per_caller_and_per_tenant(app_for: Any) -> None:
    client: TestClient = app_for(chat_rate_limit="2/minute", tenant_chat_rate_limit="3/minute")

    def ask(user: str, tenant: str = "demo") -> httpx.Response:
        container_of(client).llm = FakeLLM([COUNT, "Orders [1]."])
        headers = bearer(client, user, tenant_id=tenant)
        return client.post(CHAT, json={"question": "How many orders?"}, headers=headers)

    assert [ask("ana").status_code for _ in range(2)] == [200, 200]
    assert_limited(ask("ana"))
    assert ask("ben").status_code == 200  # the third question of the shop
    assert_limited(ask("ben"))  # ben's first refusal: the shop has used its three
    assert ask("ana", tenant="acme").status_code == 200  # another shop counts on its own


def test_every_call_of_a_caller_counts_toward_the_api_limit(app_for: Any) -> None:
    client: TestClient = app_for(rate_limit="3/minute")
    assert [client.get(KEYS).status_code for _ in range(3)] == [200, 200, 200]
    assert_limited(client.get(KEYS))
    assert client.get(KEYS, headers=bearer(client, "someone-else")).status_code == 200
    # Callers without a token are not counted here (login and widget have their own limits).
    assert all(
        client.get("/api/v1/health", headers={"Authorization": ""}).status_code in (200, 503)
        for _ in range(5)
    )


def test_logins_are_limited_per_client_address(app_for: Any) -> None:
    client: TestClient = app_for(login_rate_limit="2/minute")
    client.headers.pop("Authorization")

    def log_in(via: TestClient) -> httpx.Response:
        email = f"nobody-{uuid.uuid4().hex[:8]}@example.com"
        return via.post(LOGIN, json={"email": email, "password": "not the password"})

    assert [log_in(client).status_code for _ in range(2)] == [401, 401]
    assert_limited(log_in(client))
    assert log_in(from_elsewhere(client)).status_code == 401


def test_widget_sessions_are_limited_per_key_and_address_and_per_key(app_for: Any) -> None:
    client: TestClient = app_for(
        widget_session_rate_limit="2/minute", widget_key_rate_limit="3/minute"
    )

    def new_key() -> str:
        response = client.post(KEYS, json={"name": "Shop", "allowed_origins": [SITE]})
        assert response.status_code == 201, response.text
        return str(response.json()["public_key"])

    def start(key: str, via: TestClient = client) -> httpx.Response:
        body = {"key": key, "origin": SITE, "visitor_id": str(uuid.uuid4())}
        return via.post(SESSIONS, json=body, headers={"Authorization": ""})

    key, other_key = new_key(), new_key()
    elsewhere = from_elsewhere(client)
    assert [start(key).status_code for _ in range(2)] == [200, 200]
    assert_limited(start(key))  # this address, this key
    assert start(key, elsewhere).status_code == 200  # the key's third session
    assert_limited(start(key, elsewhere))  # the key as a whole
    assert start(other_key).status_code == 200


# --------------------------------------------------------------------------- body sizes


def assert_too_large(response: httpx.Response, limit: int) -> None:
    assert response.status_code == 413, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["connection"] == "close"
    assert response.headers["x-content-type-options"] == "nosniff"
    body = response.json()
    assert body["type"] == "urn:kbbot:problem:payload-too-large"
    assert body["title"] == "Request Entity Too Large"
    assert body["detail"] == f"The request is larger than the limit of {limit:,} bytes."
    assert body["request_id"] == response.headers["x-request-id"]


def test_bodies_over_the_limit_are_refused(app_for: Any) -> None:
    client: TestClient = app_for(max_body_kb=1)
    big = {"question": "x" * 2000}
    assert_too_large(client.post(CHAT, json=big), 1024)

    def stream() -> Iterator[bytes]:  # no Content-Length, like the Next.js forward
        yield b'{"question": "'
        for _ in range(4):
            yield b"y" * 512
        yield b'"}'

    chunked = client.post(CHAT, content=stream(), headers={"content-type": "application/json"})
    assert_too_large(chunked, 1024)
    container_of(client).llm = FakeLLM([COUNT, "Orders [1]."])
    assert client.post(CHAT, json={"question": "How many orders?"}).status_code == 200


def test_uploads_may_be_as_large_as_the_upload_limit(app_for: Any) -> None:
    client: TestClient = app_for(max_body_kb=1)
    limit = 20 * 1024 * 1024 + 1024 * 1024  # max_upload_mb (20) and room for the form
    small_file = {"file": ("notes.txt", b"z" * 4096, "text/plain")}
    assert client.post(UPLOAD_PATH, files=small_file).status_code != 413
    huge = client.post(UPLOAD_PATH, content=b"0" * (limit + 1), headers={"content-type": "x/y"})
    assert_too_large(huge, limit)


# --------------------------------------------------------------------------- headers, CORS


def test_every_answer_carries_the_security_headers(app_for: Any) -> None:
    client: TestClient = app_for()
    for response in (client.get("/api/v1/health"), client.get("/api/v1/nowhere")):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cross-origin-resource-policy"] == "same-origin"
        assert response.headers["content-security-policy"] == API_POLICY
        assert response.headers["cache-control"] == "no-store"

    container_of(client).llm = FakeLLM([COUNT, "Orders [1]."])
    stream = client.post(CHAT, json={"question": "How many orders?"})
    assert stream.headers["cache-control"] == "no-cache"  # the stream's own value is kept

    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "content-security-policy" not in docs.headers  # it loads its scripts from a CDN
    assert docs.headers["x-frame-options"] == "DENY"


def preflight(client: TestClient, origin: str) -> httpx.Response:
    headers = {"Origin": origin, "Access-Control-Request-Method": "GET"}
    return client.options("/api/v1/health", headers=headers)


def test_cors_is_closed_unless_sites_are_named(
    app_for: Any, migrated_settings: Settings, tmp_path: Path
) -> None:
    closed = app_for()
    assert "access-control-allow-origin" not in preflight(closed, "http://localhost:3000").headers
    assert (
        "access-control-allow-origin"
        not in closed.get("/api/v1/health", headers={"Origin": "http://localhost:3000"}).headers
    )

    app = migrated_settings.app.model_copy(update={"cors_origins": ["http://localhost:3000"]})
    settings = configured(migrated_settings.model_copy(update={"app": app}), tmp_path)
    with TestClient(create_app(settings)) as open_client:
        allowed = preflight(open_client, "http://localhost:3000")
        assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
        refused = preflight(open_client, "https://evil.example")
        assert "access-control-allow-origin" not in refused.headers


# --------------------------------------------------------------------------- production


def production(settings: Settings, **app: Any) -> Settings:
    return settings.model_copy(
        update={
            "app": settings.app.model_copy(update={"env": "production", **app}),
            "auth": settings.auth.model_copy(update={"secret_key": SecretStr("k" * 32)}),
            "llm": settings.llm.model_copy(update={"api_key": SecretStr("gsk_test")}),
        }
    )


def test_production_refuses_unsafe_settings(migrated_settings: Settings) -> None:
    unsafe = migrated_settings.model_copy(
        update={
            "app": migrated_settings.app.model_copy(
                update={"env": "production", "debug": True, "cors_origins": ["*"]}
            ),
            "auth": migrated_settings.auth.model_copy(update={"secret_key": SecretStr("short")}),
            "llm": migrated_settings.llm.model_copy(update={"api_key": None}),
        }
    )
    with pytest.raises(ConfigurationError) as refused:
        create_app(unsafe)
    message = str(refused.value)
    assert message.startswith("Refusing to start in production:\n- ")
    for setting in ("SECRET_KEY", "LLM__API_KEY", "DEBUG", "CORS_ORIGINS"):
        assert f"KBBOT_{setting}" in message or setting in message
    assert "short" not in message  # the secret itself is never shown


def test_production_hides_the_api_description(migrated_settings: Settings) -> None:
    with TestClient(create_app(production(migrated_settings))) as client:
        assert client.get("/api/v1/health").status_code in (200, 503)
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404, path
