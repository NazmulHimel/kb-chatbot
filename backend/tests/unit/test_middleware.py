"""The body-size and header middleware on bare ASGI apps: the cases the real app cannot show."""

from __future__ import annotations

import json
from typing import Any

from starlette.types import Message, Receive, Scope, Send

from kbbot.api.middleware import API_POLICY, BodySizeLimitMiddleware, SecurityHeadersMiddleware


def http_scope(path: str = "/x", headers: list[tuple[bytes, bytes]] | None = None) -> Scope:
    return {"type": "http", "method": "POST", "path": path, "headers": headers or []}


def body_of(chunks: list[bytes]) -> Receive:
    messages = [
        {"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1}
        for i, chunk in enumerate(chunks)
    ]

    async def receive() -> Message:
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    return receive


async def run(app: Any, scope: Scope, receive: Receive) -> list[Message]:
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)
    return sent


async def read_all(receive: Receive) -> bytes:
    body = b""
    while True:
        message = await receive()
        body += bytes(message.get("body", b""))
        if not message.get("more_body"):
            return body


async def answer(send: Send, status: int, headers: list[tuple[bytes, bytes]] | None = None) -> None:
    await send({"type": "http.response.start", "status": status, "headers": headers or []})
    await send({"type": "http.response.body", "body": b"ok"})


async def echo(scope: Scope, receive: Receive, send: Send) -> None:
    await read_all(receive)
    await answer(send, 200)


async def catches_everything(scope: Scope, receive: Receive, send: Send) -> None:
    try:
        await read_all(receive)
    except Exception:
        await answer(send, 400)  # "could not parse the body"
        return
    await answer(send, 200)


async def answers_first(scope: Scope, receive: Receive, send: Send) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await read_all(receive)
    await send({"type": "http.response.body", "body": b"late"})


async def test_the_apps_own_answer_to_a_cut_off_body_becomes_413() -> None:
    app = BodySizeLimitMiddleware(catches_everything, max_bytes=10)
    sent = await run(app, http_scope(), body_of([b"12345", b"67890", b"x"]))
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.body"]
    assert sent[0]["status"] == 413
    assert json.loads(sent[1]["body"])["status"] == 413


async def test_bodies_at_the_limit_pass() -> None:
    app = BodySizeLimitMiddleware(echo, max_bytes=10)
    assert (await run(app, http_scope(), body_of([b"12345", b"67890"])))[0]["status"] == 200
    declared = http_scope(headers=[(b"content-length", b"10")])
    assert (await run(app, declared, body_of([b"1234567890"])))[0]["status"] == 200


async def test_a_declared_length_over_the_limit_is_refused_unread() -> None:
    async def never_called(scope: Scope, receive: Receive, send: Send) -> None:
        raise AssertionError("the app must not run")

    app = BodySizeLimitMiddleware(never_called, max_bytes=10, max_bytes_by_path={"/big": 100})
    sent = await run(app, http_scope(headers=[(b"content-length", b"11")]), body_of([b""]))
    assert sent[0]["status"] == 413
    big = BodySizeLimitMiddleware(echo, max_bytes=10, max_bytes_by_path={"/big": 100})
    sent = await run(big, http_scope("/big", [(b"content-length", b"50")]), body_of([b"x" * 50]))
    assert sent[0]["status"] == 200


async def test_an_answer_already_begun_is_not_replaced() -> None:
    app = BodySizeLimitMiddleware(answers_first, max_bytes=4)
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    try:
        await app(http_scope(), body_of([b"12345"]), send)
    except Exception as exc:  # the server then closes the connection
        failure = type(exc).__name__
    else:
        failure = ""
    assert failure == "_BodyTooLarge"
    assert [m.get("status") for m in sent] == [200]  # no second start, no 413 mixed in


async def test_other_scopes_pass_through() -> None:
    seen: list[str] = []

    async def lifespan_app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(scope["type"])

    for middleware in (
        BodySizeLimitMiddleware(lifespan_app, max_bytes=1),
        SecurityHeadersMiddleware(lifespan_app),
    ):
        await middleware({"type": "lifespan"}, body_of([]), _no_send)
    assert seen == ["lifespan", "lifespan"]


async def _no_send(message: Message) -> None:
    raise AssertionError("nothing is sent")


async def test_headers_the_app_sets_itself_are_kept() -> None:
    async def framed(scope: Scope, receive: Receive, send: Send) -> None:
        await answer(
            send, 200, [(b"cache-control", b"no-cache"), (b"x-frame-options", b"SAMEORIGIN")]
        )

    sent = await run(SecurityHeadersMiddleware(framed), http_scope(), body_of([b""]))
    headers = {k.decode(): v.decode() for k, v in sent[0]["headers"]}
    assert headers["cache-control"] == "no-cache"
    assert headers["x-frame-options"] == "SAMEORIGIN"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["content-security-policy"] == API_POLICY
