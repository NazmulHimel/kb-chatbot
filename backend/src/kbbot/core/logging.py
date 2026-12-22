"""Structured JSON logging with request context.

Every log line of a request carries ``request_id`` (bound by
:class:`RequestContextMiddleware`), and once the access token is read also ``tenant_id`` and
``user_id``; the middleware logs each request's latency. Personal
data (e-mails, phone and card numbers) is masked in every line, exceptions included, so a
logged question never stores a customer's contact details.
"""

from __future__ import annotations

import logging
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kbbot.core.pii import mask_pii

REQUEST_ID_HEADER = "x-request-id"
DEFAULT_TENANT_ID = "demo"
# Fields written by the logging pipeline itself; everything else may hold user text.
_UNMASKED_FIELDS = frozenset({"timestamp", "level", "logger", "request_id", "tenant_id", "user_id"})


def mask_pii_processor(_logger: Any, _method: str, event_dict: Any) -> Any:
    """structlog processor: mask personal data in every field (nested values included)."""
    for key, value in event_dict.items():
        if key not in _UNMASKED_FIELDS:
            event_dict[key] = _masked(value)
    return event_dict


def _masked(value: Any) -> Any:
    if isinstance(value, str):
        return mask_pii(value)
    if isinstance(value, list | tuple):
        return [_masked(v) for v in value]  # rendered as a JSON list either way
    if isinstance(value, dict):
        return {k: _masked(v) for k, v in value.items()}
    return value


def configure_logging(level: str = "INFO", *, json: bool = True) -> None:
    """Configure structlog and route standard-library logs through the same renderer."""
    shared: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]
    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer(ensure_ascii=False)
        if json
        else structlog.dev.ConsoleRenderer()
    )
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.format_exc_info,
            mask_pii_processor,  # after format_exc_info, so tracebacks are masked too
            renderer,
        ],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    # The middleware already logs each request with timing and ids.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


@contextmanager
def log_step(step: str, **fields: Any) -> Iterator[None]:
    """Log how long a pipeline step (retrieval, LLM call, SQL...) took."""
    logger = structlog.get_logger("kbbot.timing")
    start = time.perf_counter()
    try:
        yield
    finally:
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.info("step.completed", step=step, duration_ms=duration_ms, **fields)


class RequestContextMiddleware:
    """Pure ASGI middleware: binds request_id and logs request latency.

    The tenant is not taken from any header: the access token names it (``api.deps``).

    Written without ``BaseHTTPMiddleware`` so streaming (SSE) responses are not buffered.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.log = structlog.get_logger("kbbot.request")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        request_id = headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        status_code = 500
        start = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            self.log.info(
                "request.completed",
                method=scope["method"],
                path=scope["path"],
                status=status_code,
                duration_ms=round((time.perf_counter() - start) * 1000, 2),
            )
            structlog.contextvars.clear_contextvars()
