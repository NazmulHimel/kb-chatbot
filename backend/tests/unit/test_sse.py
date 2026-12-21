import json
from collections.abc import AsyncGenerator
from typing import Any

import pytest

from kbbot.api.sse import encode, event_stream
from kbbot.application.chat.answer_question import FAILED
from kbbot.application.chat.events import (
    ChatEvent,
    Citations,
    Done,
    Error,
    Meta,
    SqlBlock,
    Token,
)
from kbbot.domain.models import Citation, Language, Route

META = Meta(conversation_id="c1", message_id="m1", language=Language.BN, route=Route.SQL)


def parse(frame: str) -> tuple[str, Any]:
    """Strict: exactly an event line, a data line and a blank line."""
    event, data, *rest = frame.split("\n")
    assert rest == ["", ""]
    assert event.startswith("event: ")
    assert data.startswith("data: ")
    return event.removeprefix("event: "), json.loads(data.removeprefix("data: "))


@pytest.mark.parametrize(
    ("event", "data"),
    [
        (
            META,
            {
                "type": "meta",
                "conversation_id": "c1",
                "message_id": "m1",
                "language": "bn",
                "route": "sql",
            },
        ),
        (
            Token("line 1\r\n\nডেলিভারি\u2028 "),
            {"type": "token", "text": "line 1\r\n\nডেলিভারি\u2028 "},
        ),
        (
            SqlBlock(
                sql="SELECT 1",
                columns=("a", "b", "c", "d"),
                rows=((1, 2.5, "x", None), (True, float("inf"), "", 10**17)),
                truncated=True,
            ),
            {
                "type": "sql",
                "sql": "SELECT 1",
                "columns": ["a", "b", "c", "d"],
                "rows": [[1, 2.5, "x", None], [True, None, "", 10**17]],  # JSON has no Infinity
                "truncated": True,
            },
        ),
        (
            Citations((Citation(index=2, title="Returns", chunk_id="k1"),)),
            {
                "type": "citations",
                "items": [
                    {"index": 2, "title": "Returns", "uri": None, "chunk_id": "k1", "snippet": None}
                ],
            },
        ),
        (
            Done(message_id="m1", answered=False),
            {"type": "done", "message_id": "m1", "answered": False},
        ),
        (Error(code="x", message="y"), {"type": "error", "code": "x", "message": "y"}),
    ],
)
def test_each_event_is_one_frame(event: ChatEvent, data: dict[str, Any]) -> None:
    name, sent = parse(encode(event))
    assert name == data["type"]
    assert sent == data


async def test_a_failure_while_streaming_becomes_an_error_event() -> None:
    async def broken() -> AsyncGenerator[ChatEvent, None]:
        yield Token("a")
        raise RuntimeError("secret path")

    frames = [parse(f) async for f in event_stream(META, broken())]
    assert [name for name, _ in frames] == ["meta", "token", "error"]
    assert frames[-1][1]["message"] == FAILED[Language.BN]


async def test_an_event_that_cannot_be_sent_ends_the_stream_with_an_error() -> None:
    async def events() -> AsyncGenerator[ChatEvent, None]:
        yield SqlBlock(sql="", columns=("a",), rows=((object(),),), truncated=False)
        yield Done(message_id="m1", answered=True)

    assert [parse(f)[0] async for f in event_stream(META, events())] == ["meta", "error"]
