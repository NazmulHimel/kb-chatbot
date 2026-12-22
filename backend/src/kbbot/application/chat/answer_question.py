"""Answer one chat message: the whole pipeline, as a stream of events.

guardrails -> conversation -> rewrite -> route -> documents and/or shop data -> answer.

* **Grounded:** the model sees only the numbered sources and cites them as ``[n]``. With no
  source at all the answer is a fixed "I don't know", without a model call.
* **"I don't know" is detectable:** vector search always returns *something*, so the model has
  to judge whether the sources help. If not, it answers ``NO_ANSWER``; the start of the stream
  is held back until it cannot be that marker, which is replaced by the fixed text. Such
  messages are saved with ``answered: false`` (the gap report reads that).
* **Shop data is best effort:** if no usable query comes out, or there is no shop database, the
  documents are searched instead. This also catches questions routed there by mistake.
* **Saved:** the user's message before any model call, the answer with its metadata (route,
  sources, SQL, timings, token usage) before ``Done``. If the answer breaks off, the part the
  user saw is saved with the error code, also when the user stops it (``stopped``).
* **Refused questions** are saved too, marked ``blocked``, and are left out of the history the
  rewriter sees, so a blocked prompt injection cannot come back through a follow-up.

Errors before ``Meta`` (an unknown conversation, a database failure) are raised, so the API
can still answer with an HTTP status. Later ones become an ``Error`` event.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, AsyncIterator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any

import structlog

from kbbot.application.chat.conversations import find_conversation
from kbbot.application.chat.events import (
    ChatEvent,
    Citations,
    Done,
    Error,
    Meta,
    SqlBlock,
    Token,
)
from kbbot.application.chat.guardrails import GuardrailResult, Guardrails
from kbbot.application.chat.rewrite import RewriteQuestion
from kbbot.application.chat.router import RouteQuestion
from kbbot.application.chat.text import CITATION, plain
from kbbot.application.retrieval.retrieve import Retrieve
from kbbot.application.sql.generate_sql import GenerateSQL, SQLAnswer
from kbbot.core.concurrency import finish_despite_disconnect
from kbbot.core.errors import (
    LLM_ERRORS,
    DomainError,
    LLMOutputInvalid,
    ServiceUnavailable,
    SQLExecutionFailed,
    SQLNotAnswerable,
    UnsafeSQL,
)
from kbbot.domain.ids import new_id
from kbbot.domain.models import (
    Citation,
    Conversation,
    KnowledgeKind,
    Language,
    LLMMessage,
    Message,
    RetrievedChunk,
    Role,
    Route,
    UsageCollector,
    freeze,
    utcnow,
)
from kbbot.domain.ports import ConversationRepository, LLMPort
from kbbot.prompts import render_prompt

log = structlog.get_logger(__name__)

NO_ANSWER = "NO_ANSWER"
STOPPED = "stopped"  # error code of an answer whose reader left
DONT_KNOW = {
    Language.EN: (
        "I'm sorry, I don't know the answer to that. "
        "Please contact our support team, or try asking in a different way."
    ),
    Language.BN: (
        "দুঃখিত, এই প্রশ্নের উত্তর আমার জানা নেই। "
        "অনুগ্রহ করে আমাদের সাপোর্ট টিমের সাথে যোগাযোগ করুন, অথবা প্রশ্নটি অন্যভাবে করে দেখুন।"
    ),
}
BUSY = {
    Language.EN: "The assistant is busy right now. Please try again in a minute.",
    Language.BN: "সহকারী এই মুহূর্তে ব্যস্ত। অনুগ্রহ করে এক মিনিট পরে আবার চেষ্টা করুন।",
}
FAILED = {
    Language.EN: "Something went wrong. Please try again.",
    Language.BN: "কোথাও একটি সমস্যা হয়েছে। অনুগ্রহ করে আবার চেষ্টা করুন।",
}
SHOP_DATA = "Shop database"
TITLE_CHARS = 80
SNIPPET_CHARS = 300
PROMPT_ROWS = 50  # of the result; the user gets every row in the SqlBlock
PROMPT_CELL_CHARS = 200

_LANGUAGE_NAMES = {Language.EN: "English", Language.BN: "Bangla"}
# The shop data gives no answer: no usable query (or no usable model output), or no database.
_NO_SHOP_DATA = (
    SQLNotAnswerable,
    UnsafeSQL,
    SQLExecutionFailed,
    LLMOutputInvalid,
    ServiceUnavailable,
)
# These messages name the provider or say how to fix the server.
_BUSY_ERRORS = (*LLM_ERRORS, ServiceUnavailable)
_MARKUP = " \t\r\n*_`\"'"  # models sometimes write **NO_ANSWER** or `NO_ANSWER`


@dataclass(frozen=True, slots=True)
class _Source:
    """A numbered source of the answer prompt."""

    citation: Citation
    text: str

    @property
    def index(self) -> int:
        return self.citation.index

    @property
    def title(self) -> str:
        return self.citation.title


@dataclass(slots=True)
class _Turn:
    """One question on its way to an answer."""

    tenant_id: str
    conversation_id: str
    language: Language
    message_id: str = field(default_factory=new_id)
    started: float = field(default_factory=time.perf_counter)
    usage: UsageCollector = field(default_factory=UsageCollector)
    timings: dict[str, float] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    citations: tuple[Citation, ...] = ()
    answered: bool = True
    text: str = ""  # what the user has seen so far

    def elapsed_ms(self) -> float:
        return round((time.perf_counter() - self.started) * 1000, 2)

    @contextmanager
    def timed(self, step: str) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        finally:
            self.timings[step] = round((time.perf_counter() - start) * 1000, 2)


class AnswerQuestion:
    """The chat use case."""

    def __init__(
        self,
        *,
        guardrails: Guardrails,
        rewrite: RewriteQuestion,
        route: RouteQuestion,
        retrieve: Retrieve,
        generate_sql: GenerateSQL,
        llm: LLMPort,
        conversations: ConversationRepository,
        history_messages: int = 6,
        max_answer_tokens: int = 1024,
    ) -> None:
        self._guardrails = guardrails
        self._rewrite = rewrite
        self._route = route
        self._retrieve = retrieve
        self._generate_sql = generate_sql
        self._llm = llm
        self._conversations = conversations
        self._history_messages = history_messages
        self._max_answer_tokens = max_answer_tokens

    async def execute(
        self,
        tenant_id: str,
        question: str,
        *,
        conversation_id: str | None = None,
        user_id: str | None = None,
        shop_data: bool = True,
    ) -> AsyncGenerator[ChatEvent, None]:
        """Starts a new conversation without ``conversation_id``. See the module docs for the
        order of events. Without ``shop_data`` (widget visitors, design decision 4) a question
        the router sends to the shop's data is answered from the documents only."""
        verdict = self._guardrails.check(question)
        conversation, history = await self._open(tenant_id, conversation_id, user_id, verdict)
        blocked = {"blocked": str(verdict.blocked)} if verdict.blocked else {}
        await self._conversations.add_message(
            Message(
                tenant_id=tenant_id,
                conversation_id=conversation.id,
                role=Role.USER,
                content=verdict.question[: self._guardrails.max_chars],
                metadata=freeze(blocked),
            )
        )
        turn = _Turn(tenant_id, conversation.id, verdict.language, metadata=dict(blocked))

        if verdict.reply is not None:
            yield self._meta(turn, None)
            turn.text, turn.answered = verdict.reply, False
            yield Token(verdict.reply)
            yield await self._finish(turn)
            return

        with turn.timed("rewrite"):
            rewritten = await self._rewrite.execute(verdict.question, history, usage=turn.usage)
        standalone = plain(rewritten.question)
        with turn.timed("route"):
            decision = await self._route.execute(
                standalone, language=verdict.language, usage=turn.usage
            )
        route = decision.route
        if not shop_data and route in (Route.SQL, Route.HYBRID):
            turn.metadata["route_wanted"] = str(route)
            route = Route.RAG
        turn.metadata |= {
            "route": str(route),
            "route_reason": decision.reason,
            "standalone_question": standalone,
        }
        yield self._meta(turn, route)

        try:
            async for event in self._answer(turn, route, standalone):
                if isinstance(event, Token):
                    turn.timings.setdefault("first_token", turn.elapsed_ms())
                    turn.text += event.text
                yield event
            done = await self._finish(turn)
        except Exception as exc:  # the stream has started: report it as an event
            yield await self._fail(turn, exc)
        except BaseException:  # closed or cancelled: the reader pressed stop or left
            await self._save_partial(turn, STOPPED)
            log.info("chat.stopped", route=str(route), chars=len(turn.text))
            raise
        else:
            yield done

    @staticmethod
    def _meta(turn: _Turn, route: Route | None) -> Meta:
        return Meta(
            conversation_id=turn.conversation_id,
            message_id=turn.message_id,
            language=turn.language,
            route=route,
        )

    # ------------------------------------------------------------------ conversation

    async def _open(
        self,
        tenant_id: str,
        conversation_id: str | None,
        user_id: str | None,
        verdict: GuardrailResult,
    ) -> tuple[Conversation, list[Message]]:
        """The conversation (a new one if no id is given) and its recent history."""
        if conversation_id is None:
            title = " ".join(verdict.question.split())[:TITLE_CHARS] or None
            conversation = Conversation(tenant_id=tenant_id, user_id=user_id, title=title)
            await self._conversations.save_conversation(conversation)
            return conversation, []
        found = await find_conversation(self._conversations, tenant_id, conversation_id, user_id)
        await self._conversations.save_conversation(replace(found, updated_at=utcnow()))
        if self._history_messages == 0:
            return found, []
        # Twice as many as needed, because refused turns are skipped.
        recent = await self._conversations.list_messages(
            tenant_id, found.id, limit=2 * self._history_messages
        )
        return found, [m for m in recent if not m.metadata.get("blocked")]

    async def _finish(self, turn: _Turn) -> Done:
        await self._save(turn)
        log.info(
            "chat.answered",
            route=turn.metadata.get("route"),
            answered=turn.answered,
            citations=len(turn.citations),
            llm_calls=turn.usage.calls,
            total_ms=turn.timings["total"],
        )
        return Done(message_id=turn.message_id, answered=turn.answered)

    async def _fail(self, turn: _Turn, exc: Exception) -> Error:
        if isinstance(exc, DomainError):
            # The error's own message is for the log, not for a customer.
            messages = BUSY if isinstance(exc, _BUSY_ERRORS) else FAILED
            error = Error(code=exc.code, message=messages[turn.language])
            log.warning("chat.failed", code=exc.code, error=exc.message)
        else:
            error = Error(code="internal-error", message=FAILED[turn.language])
            log.error("chat.failed", code=error.code, exc_info=exc)
        await self._save_partial(turn, error.code)
        return error

    async def _save_partial(self, turn: _Turn, code: str) -> None:
        """What the user saw of an answer that broke off. Never raises."""
        if not turn.text:
            return
        turn.answered = False
        turn.metadata["error"] = code
        try:
            await self._save(turn)
        except Exception as exc:  # already failing: the first error counts
            log.error("chat.partial_not_saved", exc_info=exc)

    async def _save(self, turn: _Turn) -> None:
        turn.timings["total"] = turn.elapsed_ms()
        usage = turn.usage
        message = Message(
            id=turn.message_id,
            tenant_id=turn.tenant_id,
            conversation_id=turn.conversation_id,
            role=Role.ASSISTANT,
            content=turn.text,
            citations=turn.citations,
            metadata=freeze(
                turn.metadata
                | {
                    "language": str(turn.language),
                    "answered": turn.answered,
                    "model": self._llm.model_name,
                    "timings_ms": dict(turn.timings),
                    "usage": {
                        "prompt_tokens": usage.prompt_tokens,
                        "completion_tokens": usage.completion_tokens,
                        "llm_calls": usage.calls,
                    },
                }
            ),
        )
        with finish_despite_disconnect():
            await self._conversations.add_message(message)

    # ------------------------------------------------------------------ answer

    async def _answer(self, turn: _Turn, route: Route, question: str) -> AsyncIterator[ChatEvent]:
        if route is Route.CHITCHAT:
            language = _LANGUAGE_NAMES[turn.language]
            async for token in self._stream(
                turn, render_prompt("chitchat", language=language), question
            ):
                yield Token(token)
            return

        chunks, data = await self._gather(turn, route, question)
        turn.metadata["chunk_ids"] = [c.id for c in chunks]
        turn.metadata["from_verified"] = any(c.from_verified for c in chunks)
        if data is not None:
            turn.metadata |= {"sql": data.sql, "row_count": data.result.row_count}
            yield SqlBlock(
                sql=data.sql,
                columns=data.result.columns,
                rows=data.result.rows,
                truncated=data.result.truncated,
            )
        sources = _sources(chunks, data)
        if not sources:
            turn.answered = False
            yield Token(DONT_KNOW[turn.language])
            return

        system = render_prompt(
            "answer", language=_LANGUAGE_NAMES[turn.language], no_answer=NO_ANSWER
        )
        user = render_prompt("answer_input", sources=sources, question=question)
        async for token in self._stream(turn, system, user):
            yield Token(token)
        if not turn.answered:
            yield Token(DONT_KNOW[turn.language])
            return
        cited = {int(n) for m in CITATION.finditer(turn.text) for n in m[1].split(",")}
        turn.citations = tuple(s.citation for s in sources if s.index in cited)
        if turn.citations:
            yield Citations(turn.citations)

    async def _stream(self, turn: _Turn, system: str, user: str) -> AsyncIterator[str]:
        """The model's answer; nothing, and ``turn.answered = False``, if it is NO_ANSWER."""
        messages = [LLMMessage("system", system), LLMMessage("user", user)]
        held: str | None = ""  # the start of the answer, until it cannot be the marker
        with turn.timed("answer"):
            async for token in self._llm.stream(
                messages, max_tokens=self._max_answer_tokens, usage=turn.usage
            ):
                if held is None:
                    yield plain(token)
                    continue
                held = (held + plain(token)).lstrip()
                bare = held.lstrip(_MARKUP)
                if bare.startswith(NO_ANSWER):
                    turn.answered = False  # read on (without showing it) to get the usage
                elif not NO_ANSWER.startswith(bare):
                    yield held
                    held = None
        if held is None or not turn.answered:
            return
        if not held:
            raise LLMOutputInvalid("The model returned an empty answer")
        yield held  # a very short answer that happens to start like the marker ("NO")

    # ------------------------------------------------------------------ sources

    async def _gather(
        self, turn: _Turn, route: Route, question: str
    ) -> tuple[list[RetrievedChunk], SQLAnswer | None]:
        if route is Route.RAG:
            return await self._documents(turn, question), None
        if route is Route.HYBRID:
            try:
                async with asyncio.TaskGroup() as group:
                    documents = group.create_task(self._documents(turn, question))
                    shop = group.create_task(self._shop_data(turn, question))
            except ExceptionGroup as errors:
                raise errors.exceptions[0] from None  # keep the domain error's code
            return documents.result(), shop.result()
        data = await self._shop_data(turn, question)
        return ([], data) if data is not None else (await self._documents(turn, question), None)

    async def _documents(self, turn: _Turn, question: str) -> list[RetrievedChunk]:
        with turn.timed("retrieve"):
            return await self._retrieve.execute(turn.tenant_id, question)

    async def _shop_data(self, turn: _Turn, question: str) -> SQLAnswer | None:
        with turn.timed("sql"):
            try:
                return await self._generate_sql.execute(turn.tenant_id, question, usage=turn.usage)
            except _NO_SHOP_DATA as exc:
                turn.metadata["sql_error"] = exc.code
                log.warning("chat.no_shop_data", code=exc.code, error=exc.message)
                return None


def _sources(chunks: Sequence[RetrievedChunk], data: SQLAnswer | None) -> list[_Source]:
    """Numbered from 1: the documents, then the query result."""
    sources = [
        _Source(
            Citation(
                index=i,
                title=chunk.title or "Document",
                uri=chunk.uri,
                chunk_id=chunk.id if chunk.kind is KnowledgeKind.CHUNK else None,
                snippet=_cut(" ".join(chunk.text.split()), SNIPPET_CHARS),
            ),
            chunk.text,
        )
        for i, chunk in enumerate(chunks, start=1)
    ]
    if data is not None:
        citation = Citation(index=len(sources) + 1, title=SHOP_DATA, snippet=data.sql)
        sources.append(_Source(citation, _table(data)))
    return sources


def _table(data: SQLAnswer) -> str:
    """The query and its result as text for the model."""
    result = data.result
    lines = [f"Query: {data.sql}"]
    if not result.rows:
        return "\n".join([*lines, "The query found no rows."])
    lines.append(" | ".join(result.columns))
    for row in result.rows[:PROMPT_ROWS]:
        lines.append(" | ".join(_cell(v) for v in row))
    if result.truncated or result.row_count > PROMPT_ROWS:
        shown = min(PROMPT_ROWS, result.row_count)
        lines.append(f"(only the first {shown} rows are shown; there are more)")
    return "\n".join(lines)


def _cell(value: Any) -> str:
    return "none" if value is None else _cut(" ".join(str(value).split()), PROMPT_CELL_CHARS)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"
