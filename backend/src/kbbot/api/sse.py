"""Chat events as server-sent events (``text/event-stream``).

Each event is one frame: its name, and one line of JSON (see :mod:`kbbot.api.schemas.chat`)::

    event: token
    data: {"type":"token","text":"Within 7 days"}
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing

import structlog
from starlette.responses import StreamingResponse

from kbbot.api.schemas.chat import event_out
from kbbot.application.chat.answer_question import FAILED
from kbbot.application.chat.events import ChatEvent, Error, Meta
from kbbot.domain.models import Language

log = structlog.get_logger(__name__)


class EventStreamResponse(StreamingResponse):
    """A streaming response that browsers and proxies neither cache nor buffer."""

    media_type = "text/event-stream"

    def __init__(self, content: AsyncIterator[str]) -> None:
        super().__init__(content, headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def encode(event: ChatEvent) -> str:
    """One frame. JSON escapes line breaks, so the data is always a single line."""
    data = event_out(event)
    return f"event: {data.type}\ndata: {data.model_dump_json()}\n\n"


async def event_stream(
    first: ChatEvent, rest: AsyncGenerator[ChatEvent, None]
) -> AsyncIterator[str]:
    """``first`` (already fetched, see the chat route) and the ``rest`` as frames.

    The status line is sent by now, so whatever fails here can only be reported as an event.
    When the client disconnects, ``rest`` is closed and the model stops writing.
    """
    language = first.language if isinstance(first, Meta) else Language.EN
    async with aclosing(rest):
        try:
            yield encode(first)
            async for event in rest:
                yield encode(event)
        except Exception as exc:
            log.error("chat.stream_failed", exc_info=exc)
            yield encode(Error(code="internal-error", message=FAILED[language]))
