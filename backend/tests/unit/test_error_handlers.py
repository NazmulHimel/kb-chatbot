import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from kbbot.core.error_handlers import PROBLEM_JSON, register_exception_handlers
from kbbot.core.errors import (
    Conflict,
    DomainError,
    Forbidden,
    LLMUnavailable,
    NotFound,
    RateLimited,
    Unauthenticated,
    UnsafeSQL,
    ValidationFailed,
)
from kbbot.core.logging import RequestContextMiddleware


class Payload(BaseModel):
    count: int


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    errors: dict[str, DomainError] = {
        "not-found": NotFound("Document 42 not found"),
        "validation": ValidationFailed("bad input"),
        "conflict": Conflict("changed"),
        "unsafe-sql": UnsafeSQL("DELETE is not allowed"),
        "llm": LLMUnavailable("Groq is down"),
        "rate": RateLimited("slow down"),
        "rate-for": RateLimited("wait", retry_after=30),
        "login": Unauthenticated("Please log in"),
        "role": Forbidden("admins only"),
        "base": DomainError("generic"),
    }

    @app.get("/raise/{name}")
    async def raise_error(name: str) -> None:
        raise errors[name]

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    @app.post("/validate")
    async def validate(payload: Payload) -> Payload:
        return payload

    return app


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("not-found", 404, "not-found"),
        ("validation", 422, "validation-failed"),
        ("conflict", 409, "conflict"),
        ("unsafe-sql", 400, "unsafe-sql"),
        ("llm", 503, "llm-unavailable"),
        ("rate", 429, "rate-limited"),
        ("rate-for", 429, "rate-limited"),
        ("login", 401, "unauthenticated"),
        ("role", 403, "forbidden"),
        ("base", 400, "domain-error"),
    ],
)
def test_domain_errors_map_to_problem_json(name: str, status: int, code: str) -> None:
    client = TestClient(_app())
    response = client.get(f"/raise/{name}", headers={"X-Request-ID": "req-1"})

    assert response.status_code == status
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["type"] == f"urn:kbbot:problem:{code}"
    assert body["status"] == status
    assert body["instance"] == f"/raise/{name}"
    assert body["request_id"] == "req-1"
    assert body["title"]


def test_unhandled_error_hides_details() -> None:
    client = TestClient(_app(), raise_server_exceptions=False)
    response = client.get("/boom")

    assert response.status_code == 500
    assert response.headers["content-type"] == PROBLEM_JSON
    assert "secret" not in response.text


def test_request_validation_is_problem_json() -> None:
    client = TestClient(_app())
    response = client.post("/validate", json={"count": "many"})

    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["type"] == "urn:kbbot:problem:request-validation"
    assert body["errors"][0]["loc"] == ["body", "count"]


def test_unknown_route_is_problem_json() -> None:
    client = TestClient(_app())
    response = client.get("/nope")

    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_JSON


def test_a_missing_login_asks_for_a_bearer_token() -> None:
    response = TestClient(_app()).get("/raise/login")
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["detail"] == "Please log in"
    assert "www-authenticate" not in TestClient(_app()).get("/raise/role").headers


def test_a_known_wait_is_sent_as_retry_after() -> None:
    assert TestClient(_app()).get("/raise/rate-for").headers["retry-after"] == "30"
    assert "retry-after" not in TestClient(_app()).get("/raise/rate").headers
