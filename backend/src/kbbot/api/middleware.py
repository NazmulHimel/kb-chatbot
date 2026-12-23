"""Pure ASGI middleware for request sizes and response headers.

Written without ``BaseHTTPMiddleware``, like ``RequestContextMiddleware``, so streamed bodies
pass through piece by piece: uploads are not held in memory, answers are not held back.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from http import HTTPStatus

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kbbot.core.error_handlers import PROBLEM_JSON, PROBLEM_TYPE_BASE
from kbbot.core.errors import PayloadTooLarge

log = structlog.get_logger(__name__)

# Every answer: JSON and event streams only, never a page to show in a frame or to sniff.
SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cross-origin-resource-policy": "same-origin",
}
API_POLICY = "default-src 'none'; frame-ancestors 'none'"


class _BodyTooLarge(Exception):  # noqa: N818 - internal signal, never leaves this module
    pass


class BodySizeLimitMiddleware:
    """Refuses request bodies over the limit with 413, without reading the rest.

    A ``Content-Length`` over the limit is refused at once. Bodies without one (the Next.js
    server forwards streams, so most have none) are counted as they arrive; once over the
    limit the app stops reading, and whatever it answers is replaced by the 413.
    """

    def __init__(
        self, app: ASGIApp, *, max_bytes: int, max_bytes_by_path: Mapping[str, int] | None = None
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.max_bytes_by_path = dict(max_bytes_by_path or {})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.max_bytes_by_path.get(scope["path"], self.max_bytes)
        declared = Headers(scope=scope).get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            await _send_too_large(send, scope, limit)
            return

        received = 0
        started = False  # the app has begun its answer
        replace = False  # the body went over the limit before that: answer 413 instead

        async def counting_receive() -> Message:
            nonlocal received, replace
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    replace = not started
                    raise _BodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if replace:
                if not started:
                    started = True
                    await _send_too_large(send, scope, limit)
                return  # the app's own answer to the broken-off body is dropped
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, guarded_send)
        except Exception:
            # Frameworks wrap the signal in errors of their own ("could not parse the body").
            if not replace:
                raise
            if not started:
                started = True
                await _send_too_large(send, scope, limit)


async def _send_too_large(send: Send, scope: Scope, limit: int) -> None:
    log.info("request.too_large", path=scope["path"], limit=limit)
    body: dict[str, object] = {
        "type": f"{PROBLEM_TYPE_BASE}{PayloadTooLarge.code}",
        "title": HTTPStatus.REQUEST_ENTITY_TOO_LARGE.phrase,
        "status": 413,
        "instance": scope["path"],
        "detail": f"The request is larger than the limit of {limit:,} bytes.",
    }
    if request_id := structlog.contextvars.get_contextvars().get("request_id"):
        body["request_id"] = request_id
    content = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", PROBLEM_JSON.encode()),
                (b"content-length", str(len(content)).encode()),
                (b"connection", b"close"),  # the rest of the body is not read
            ],
        }
    )
    await send({"type": "http.response.body", "body": content})


class SecurityHeadersMiddleware:
    """Adds :data:`SECURITY_HEADERS`, a strict policy and ``Cache-Control: no-store`` to every
    answer that does not set its own. ``unrestricted_paths`` (the API docs, which load scripts
    from a CDN) get no policy."""

    def __init__(self, app: ASGIApp, *, unrestricted_paths: Collection[str] = ()) -> None:
        self.app = app
        self.unrestricted_paths = frozenset(unrestricted_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        restricted = scope["path"] not in self.unrestricted_paths

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
                headers.setdefault("cache-control", "no-store")
                if restricted:
                    headers.setdefault("content-security-policy", API_POLICY)
            await send(message)

        await self.app(scope, receive, send_with_headers)
