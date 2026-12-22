"""Map exceptions to RFC 7807 ``application/problem+json`` responses in one place."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from kbbot.core.errors import (
    Conflict,
    DomainError,
    FetchFailed,
    Forbidden,
    LLMOutputInvalid,
    LLMUnavailable,
    NotFound,
    PayloadTooLarge,
    RateLimited,
    ServiceUnavailable,
    SQLExecutionFailed,
    SQLNotAnswerable,
    Unauthenticated,
    UnsafeSQL,
    ValidationFailed,
)

PROBLEM_JSON = "application/problem+json"
PROBLEM_TYPE_BASE = "urn:kbbot:problem:"

_STATUS_BY_ERROR: dict[type[DomainError], int] = {
    Unauthenticated: 401,
    Forbidden: 403,
    NotFound: 404,
    Conflict: 409,
    ValidationFailed: 422,
    PayloadTooLarge: 413,
    UnsafeSQL: 400,
    SQLExecutionFailed: 422,
    SQLNotAnswerable: 422,
    LLMUnavailable: 503,
    LLMOutputInvalid: 502,
    RateLimited: 429,
    FetchFailed: 502,
    ServiceUnavailable: 503,
}

log = structlog.get_logger(__name__)


def status_for(error: DomainError) -> int:
    """Return the HTTP status for a domain error, walking up its class hierarchy."""
    for cls in type(error).__mro__:
        if cls in _STATUS_BY_ERROR:
            return _STATUS_BY_ERROR[cls]
    return 400


def problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    detail: str | None = None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    """Build a problem+json response for ``request``."""
    body: dict[str, Any] = {
        "type": f"{PROBLEM_TYPE_BASE}{code}",
        "title": HTTPStatus(status).phrase,
        "status": status,
        "instance": request.url.path,
    }
    if detail:
        body["detail"] = detail
    request_id = structlog.contextvars.get_contextvars().get("request_id")
    if request_id:
        body["request_id"] = request_id
    if extra:
        body.update(extra)
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON)


async def _domain_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    status = status_for(exc)
    log.info("request.domain_error", code=exc.code, status=status)
    response = problem_response(request, status=status, code=exc.code, detail=exc.message or None)
    if isinstance(exc, Unauthenticated):
        response.headers["WWW-Authenticate"] = "Bearer"
    if isinstance(exc, RateLimited) and exc.retry_after is not None:
        response.headers["Retry-After"] = str(exc.retry_after)
    return response


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = HTTPStatus(exc.status_code).phrase.lower().replace(" ", "-")
    detail = exc.detail if isinstance(exc.detail, str) else None
    response = problem_response(request, status=exc.status_code, code=code, detail=detail)
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = [
        {"loc": list(err.get("loc", ())), "msg": err.get("msg", ""), "type": err.get("type", "")}
        for err in exc.errors()
    ]
    return problem_response(
        request,
        status=422,
        code="request-validation",
        detail="The request is not valid.",
        extra={"errors": errors},
    )


async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    log.exception("request.unhandled_error", error_type=type(exc).__name__)
    return problem_response(
        request, status=500, code="internal-error", detail="An unexpected error occurred."
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Install all problem+json handlers on ``app``."""
    app.add_exception_handler(DomainError, _domain_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unhandled_error)
