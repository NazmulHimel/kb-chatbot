import json
from collections.abc import Sequence

import pytest

from kbbot.application.chat.rewrite import MAX_HISTORY_CHARS, RewriteQuestion
from kbbot.core.errors import LLMOutputInvalid, LLMUnavailable, RateLimited
from kbbot.domain.models import LLMMessage, Message, Role
from kbbot.domain.ports import StructuredT
from tests.fakes import FakeLLM


def msg(role: Role, content: str) -> Message:
    return Message(tenant_id="demo", conversation_id="c1", role=role, content=content)


HISTORY = [
    msg(Role.USER, "Where is my order ORD-100001?"),
    msg(Role.ASSISTANT, "ORD-100001 was shipped with Pathao on 18 December."),
]


def standalone(text: str) -> str:
    return json.dumps({"question": text})


class FailingLLM(FakeLLM):
    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    async def complete_json(
        self,
        messages: Sequence[LLMMessage],
        schema: type[StructuredT],
        *,
        temperature: float | None = None,
    ) -> StructuredT:
        self.calls.append(list(messages))
        raise self.error


async def test_a_first_question_is_used_without_a_model_call() -> None:
    llm = FakeLLM()
    result = await RewriteQuestion(llm=llm).execute("  Where is my order?  ", [])
    assert (result.question, result.original, result.rewritten) == (
        "Where is my order?",
        "Where is my order?",
        False,
    )
    assert llm.calls == []


async def test_no_model_call_without_usable_history() -> None:
    llm = FakeLLM()
    only_system = [msg(Role.SYSTEM, "internal"), msg(Role.USER, "   ")]
    assert not (await RewriteQuestion(llm=llm).execute("Hi", only_system)).rewritten
    assert not (await RewriteQuestion(llm=llm, history_messages=0).execute("Hi", HISTORY)).rewritten
    assert llm.calls == []


async def test_a_follow_up_is_rewritten_from_the_history() -> None:
    llm = FakeLLM([standalone("When will order ORD-100001 arrive?")])
    result = await RewriteQuestion(llm=llm).execute("When will it arrive?", HISTORY)

    assert result.question == "When will order ORD-100001 arrive?"
    assert result.original == "When will it arrive?"
    assert result.rewritten
    [call] = llm.calls
    assert call[0].role == "system"
    assert "Keep the language of the latest message" in call[0].content
    assert call[1].role == "user"
    assert call[1].content == (
        "Conversation so far:\n<conversation>\n"
        "Customer: Where is my order ORD-100001?\n"
        "Assistant: ORD-100001 was shipped with Pathao on 18 December.\n"
        "</conversation>\n\nLatest message:\n<message>\nWhen will it arrive?\n</message>"
    )


async def test_only_the_last_messages_are_sent_and_long_ones_are_cut() -> None:
    history = [msg(Role.USER, f"question {i}") for i in range(10)]
    history.append(msg(Role.ASSISTANT, "x" * (MAX_HISTORY_CHARS + 50)))
    llm = FakeLLM([standalone("q")])
    await RewriteQuestion(llm=llm, history_messages=3).execute("and?", history)

    prompt = llm.calls[0][1].content
    assert "question 7" not in prompt
    assert "Customer: question 8\nCustomer: question 9\n" in prompt
    assert "x" * (MAX_HISTORY_CHARS - 1) + "…" in prompt
    assert "x" * MAX_HISTORY_CHARS not in prompt


async def test_an_unchanged_question_is_not_marked_rewritten() -> None:
    llm = FakeLLM([standalone("What is the return policy?")])
    result = await RewriteQuestion(llm=llm).execute("What is the\nreturn policy?", HISTORY)
    assert result.question == "What is the return policy?"
    assert not result.rewritten


async def test_bangla_follow_up() -> None:
    llm = FakeLLM([standalone("ORD-100001 কবে পৌঁছাবে?")])
    result = await RewriteQuestion(llm=llm).execute("ওটা কবে পৌঁছাবে?", HISTORY)
    assert result.question == "ORD-100001 কবে পৌঁছাবে?"
    assert result.original == "ওটা কবে পৌঁছাবে?"


@pytest.mark.parametrize(
    "error", [LLMOutputInvalid("bad"), LLMUnavailable("down"), RateLimited("429")]
)
async def test_model_failures_fall_back_to_the_original(error: Exception) -> None:
    llm = FailingLLM(error)
    result = await RewriteQuestion(llm=llm).execute("When will it arrive?", HISTORY)
    assert (result.question, result.rewritten) == ("When will it arrive?", False)
    assert len(llm.calls) == 1


@pytest.mark.parametrize("answer", ["", "   ", "x" * 600])
async def test_empty_or_runaway_rewrites_are_discarded(answer: str) -> None:
    llm = FakeLLM([standalone(answer)])
    result = await RewriteQuestion(llm=llm).execute("When will it arrive?", HISTORY)
    assert (result.question, result.rewritten) == ("When will it arrive?", False)


async def test_a_rewrite_may_add_some_context() -> None:
    longer = "When will it arrive? " + "context " * 60  # 500 characters more
    llm = FakeLLM([standalone(longer.strip())])
    result = await RewriteQuestion(llm=llm).execute("When will it arrive?", HISTORY)
    assert result.rewritten


def test_history_messages_must_not_be_negative() -> None:
    with pytest.raises(ValueError, match="history_messages"):
        RewriteQuestion(llm=FakeLLM(), history_messages=-1)
