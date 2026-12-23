"""Read-only queries of the admin panel over conversations, messages and votes.

The counting happens in SQLite (in the driver's thread), so a report over many messages does
not hold up the event loop. ``json_each`` is SQLite's own function.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Float, String, and_, case, column, func, or_, select
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from kbbot.domain.models import (
    STOPPED,
    AnswerOutcome,
    ChatStats,
    Conversation,
    ConversationFilter,
    ConversationOverview,
    Rating,
    Role,
    Route,
    StepTime,
)
from kbbot.infrastructure.db import mappers
from kbbot.infrastructure.db.models import ConversationRow, FeedbackRow, MessageRow
from kbbot.infrastructure.db.repositories import SessionFactory

# Bangla letters with a dot can be stored as one character or as two that look the same.
# Unicode normalisation always gives two; keyboards often type one.
_ONE_CHARACTER = {"\u09a1\u09bc": "\u09dc", "\u09a2\u09bc": "\u09dd", "\u09af\u09bc": "\u09df"}


def _spellings(text: str) -> set[str]:
    split = unicodedata.normalize("NFC", text)
    joined = split
    for two, one in _ONE_CHARACTER.items():
        joined = joined.replace(two, one)
    return {text, split, joined}


def _outcome(message: Any) -> ColumnElement[str]:
    """:attr:`Message.outcome` of an answer, in SQL."""
    metadata = message.metadata_
    error = metadata["error"].as_string()
    return case(
        (metadata["blocked"].as_string().is_not(None), AnswerOutcome.REFUSED.value),
        (error == STOPPED, AnswerOutcome.STOPPED.value),
        (error.is_not(None), AnswerOutcome.FAILED.value),
        (metadata["answered"].as_boolean().is_(False), AnswerOutcome.UNKNOWN.value),
        else_=AnswerOutcome.ANSWERED.value,
    )


class SqlInsightsRepository:
    """Search and statistics for admins."""

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def search_conversations(
        self,
        tenant_id: str,
        wanted: ConversationFilter,
        *,
        limit: int,
        before: tuple[datetime, str] | None = None,
    ) -> list[ConversationOverview]:
        used_at, id_ = ConversationRow.updated_at, ConversationRow.id
        query = select(ConversationRow).where(
            ConversationRow.tenant_id == tenant_id, *_matches(tenant_id, wanted)
        )
        if before is not None:
            query = query.where(
                or_(used_at < before[0], and_(used_at == before[0], id_ < before[1]))
            )
        query = query.order_by(used_at.desc(), id_.desc()).limit(limit)
        async with self._sessions() as session:
            found = [mappers.conversation_from_row(r) for r in await session.scalars(query)]
            return await self._with_counts(session, tenant_id, found)

    @staticmethod
    async def _with_counts(
        session: Any, tenant_id: str, found: Sequence[Conversation]
    ) -> list[ConversationOverview]:
        if not found:
            return []
        in_page = and_(
            MessageRow.tenant_id == tenant_id,
            MessageRow.conversation_id.in_([c.id for c in found]),
        )
        is_answer = MessageRow.role == Role.ASSISTANT.value
        unknown = and_(is_answer, _outcome(MessageRow) == AnswerOutcome.UNKNOWN.value)
        messages = await session.execute(
            select(
                MessageRow.conversation_id,
                func.count(case((MessageRow.role == Role.USER.value, 1))),
                func.count(case((unknown, 1))),
            )
            .where(in_page)
            .group_by(MessageRow.conversation_id)
        )
        counts = {id_: (questions, unknown) for id_, questions, unknown in messages}
        rated = await session.execute(
            select(MessageRow.conversation_id, FeedbackRow.rating, func.count())
            .join(FeedbackRow, FeedbackRow.message_id == MessageRow.id)
            .where(in_page, FeedbackRow.tenant_id == tenant_id)
            .group_by(MessageRow.conversation_id, FeedbackRow.rating)
        )
        votes = {(id_, Rating(rating)): count for id_, rating, count in rated}
        return [
            ConversationOverview(
                conversation=c,
                questions=counts.get(c.id, (0, 0))[0],
                unknown=counts.get(c.id, (0, 0))[1],
                up=votes.get((c.id, Rating.UP), 0),
                down=votes.get((c.id, Rating.DOWN), 0),
            )
            for c in found
        ]

    async def chat_stats(self, tenant_id: str, since: datetime) -> ChatStats:
        recent = and_(MessageRow.tenant_id == tenant_id, MessageRow.created_at >= since)
        answers = and_(recent, MessageRow.role == Role.ASSISTANT.value)
        metadata, outcome = MessageRow.metadata_, _outcome(MessageRow)
        route = metadata["route"].as_string()

        def used(name: str) -> ColumnElement[int]:
            return func.coalesce(func.sum(metadata[("usage", name)].as_integer()), 0)

        async with self._sessions() as session:
            asked = (
                await session.execute(
                    select(func.count(), func.count(MessageRow.conversation_id.distinct())).where(
                        recent, MessageRow.role == Role.USER.value
                    )
                )
            ).one()
            groups = await session.execute(
                select(
                    route,
                    outcome,
                    func.count(),
                    used("prompt_tokens"),
                    used("completion_tokens"),
                    used("llm_calls"),
                )
                .where(answers)
                .group_by(route, outcome)
            )
            routes: Counter[Route] = Counter()
            outcomes: Counter[AnswerOutcome] = Counter()
            tokens = [0, 0, 0]
            for name, result, count, *spent in groups:
                outcomes[AnswerOutcome(result)] += count
                if name is not None:  # refused questions are not routed
                    routes[Route(name)] += count
                tokens = [a + b for a, b in zip(tokens, spent, strict=True)]
            votes = await session.execute(
                select(FeedbackRow.rating, func.count())
                .where(FeedbackRow.tenant_id == tenant_id, FeedbackRow.created_at >= since)
                .group_by(FeedbackRow.rating)
            )
            # A refusal takes no time and a broken-off answer not its full time.
            complete = outcome.in_([AnswerOutcome.ANSWERED.value, AnswerOutcome.UNKNOWN.value])
            steps = await session.execute(_step_times(and_(answers, complete)))
            return ChatStats(
                questions=asked[0],
                conversations=asked[1],
                outcomes=dict(outcomes),
                routes=dict(routes),
                votes={Rating(rating): count for rating, count in votes},
                steps=tuple(
                    StepTime(step=s, count=n, average_ms=round(avg, 2), p95_ms=round(p95, 2))
                    for s, n, avg, p95 in steps
                ),
                prompt_tokens=tokens[0],
                completion_tokens=tokens[1],
                llm_calls=tokens[2],
            )


def _matches(tenant_id: str, wanted: ConversationFilter) -> list[ColumnElement[bool]]:
    """Conditions on :class:`ConversationRow`, see :class:`ConversationFilter`."""

    def has_message(message: Any, *conditions: ColumnElement[bool]) -> ColumnElement[bool]:
        period = []
        if wanted.since is not None:
            period.append(message.created_at >= wanted.since)
        if wanted.until is not None:
            period.append(message.created_at < wanted.until)
        return (
            select(message.id)
            .where(
                message.tenant_id == tenant_id,
                message.conversation_id == ConversationRow.id,
                *period,
                *conditions,
            )
            .exists()
        )

    answer = aliased(MessageRow)
    about_answer: list[ColumnElement[bool]] = []
    if wanted.route is not None:
        about_answer.append(answer.metadata_["route"].as_string() == wanted.route.value)
    if wanted.outcome is not None:
        about_answer.append(_outcome(answer) == wanted.outcome.value)
    if wanted.rating is not None:
        about_answer.append(
            select(FeedbackRow.id)
            .where(
                FeedbackRow.tenant_id == tenant_id,
                FeedbackRow.message_id == answer.id,
                FeedbackRow.rating == wanted.rating.value,
            )
            .exists()
        )

    found = []
    if about_answer:
        found.append(has_message(answer, answer.role == Role.ASSISTANT.value, *about_answer))
    if wanted.text:
        message = aliased(MessageRow)
        # LIKE ignores the case of English letters; autoescape: % and _ are ordinary characters.
        texts = [message.content.contains(t, autoescape=True) for t in _spellings(wanted.text)]
        found.append(has_message(message, or_(*texts)))
    if not found and (wanted.since is not None or wanted.until is not None):
        found.append(has_message(aliased(MessageRow)))
    return found


def _step_times(answers: ColumnElement[bool]) -> Any:
    """Step, count, average and 95th percentile of ``timings_ms``, whatever its steps are."""
    each = func.json_each(MessageRow.metadata_, "$.timings_ms").table_valued(
        column("key", String), column("value", Float), name="timing"
    )
    times = (
        select(
            each.c.key.label("step"),
            each.c.value.label("ms"),
            func.row_number()
            .over(partition_by=each.c.key, order_by=each.c.value)
            .label("position"),
            func.count().over(partition_by=each.c.key).label("total"),
        )
        .select_from(MessageRow)
        .join(each, MessageRow.id.is_not(None))  # json_each reads the message's own row
        .where(answers)
        .subquery()
    )
    # Nearest rank: the first position that is at least 95% of the count, in whole numbers.
    reached = times.c.position * 20 >= times.c.total * 19
    return select(
        times.c.step, func.count(), func.avg(times.c.ms), func.min(case((reached, times.c.ms)))
    ).group_by(times.c.step)
