import json

import pytest

from kbbot.application.chat.router import RouteQuestion, route_by_rule
from kbbot.core.errors import DomainError, LLMOutputInvalid, LLMUnavailable, RateLimited
from kbbot.domain.models import Language, Route
from kbbot.infrastructure.shop.examples import SHOP_EXAMPLES
from tests.fakes import FailingLLM, FakeLLM

BY_RULE = {
    # small talk: the whole message
    "Hi": (Route.CHITCHAT, "small_talk"),
    "Hello there!": (Route.CHITCHAT, "small_talk"),
    "Hi, good morning 🙂": (Route.CHITCHAT, "small_talk"),
    "Thank you so much!!": (Route.CHITCHAT, "small_talk"),
    "Assalamu alaikum": (Route.CHITCHAT, "small_talk"),
    "আসসালামু আলাইকুম, কেমন আছেন?": (Route.CHITCHAT, "small_talk"),
    "অনেক ধন্যবাদ।": (Route.CHITCHAT, "small_talk"),
    # order lookups
    "ORD-100001": (Route.SQL, "order_number"),
    "Where is ord 100001?": (Route.SQL, "order_number"),
    "ORD-100001 কোথায়?": (Route.SQL, "order_number"),
    "ORD-১০০০০১ এর অবস্থা কী?": (Route.SQL, "order_number"),
    "Where is my order ORD-100001?": (Route.SQL, "order_number"),
    "আমার অর্ডার ORD-100001 কোথায়?": (Route.SQL, "order_number"),
    # aggregates
    "How many orders were delivered last month?": (Route.SQL, "aggregate"),
    "Top 5 products in the last 90 days": (Route.SQL, "aggregate"),
    "Total revenue this year": (Route.SQL, "aggregate"),
    "গত মাসে কতগুলো অর্ডার বাতিল হয়েছে?": (Route.SQL, "aggregate"),
    "আজ কয়টি অর্ডার এসেছে?": (Route.SQL, "aggregate"),
    "গত ৩০ দিনে মোট বিক্রি": (Route.SQL, "aggregate"),
}

# Each has a keyword of a rule, but may need the documents (or both sources).
FOR_THE_MODEL = [
    "How many days do I have to return an item?",
    "How many products can I order at once?",
    "How many returns are allowed per customer?",
    "How many orders have I placed?",
    "What is the total delivery charge for two orders?",
    "Can I still cancel order ORD-100001?",
    "ORD-100001 arrived broken, what should I do?",
    "I want to return ORD-100001",
    "Refund ORD-100001",
    "When will ORD-100001 be refunded?",
    "ORD-100001 এর রিফান্ড কবে পাব?",
    "How many orders qualify for free delivery?",
    "How many payment options are there?",
    "Total number of couriers you work with",
    "What is the average order processing time?",
    "Show total refund time",
    "What is the average rating of products?",
    "কত টাকার অর্ডারে ডেলিভারি ফ্রি?",
    "অর্ডার করতে মোট কত টাকা দিতে হবে?",
    "পেমেন্ট করার কয়টি উপায় আছে?",
    "ORD-100001 says delivered but the box was empty",
    "How do I track my order ORD-100001?",
    "What is the average delivery time for orders?",
    "Where is my order?",
    "Hi, where is the store?",
    "Thanks, how do refunds work?",
    "How many orders were returned? What is the return policy?",
    "What is the laptop warranty?",
    "How many branches are there?",  # a count, but not of anything in the shop database
    "What is the average battery life of a power bank?",
    "আপনাদের কয়টি শাখা আছে?",
    "What is your return policy?",
    "কত দিনের মধ্যে পণ্য ফেরত দেওয়া যায়?",
    "অর্ডার ডেলিভারি হতে কতদিন লাগে?",
    "আমার কয়টি অর্ডার আছে?",
    "এই পণ্যের দাম কত?",
    "ORD-100001 কিভাবে বাতিল করবো?",
    "amar order kothay?",
    "",
    "???",
]


def choice(route: str, reason: str = "because") -> str:
    return json.dumps({"route": route, "reason": reason})


@pytest.mark.parametrize(("question", "expected"), BY_RULE.items())
async def test_clear_questions_need_no_model_call(
    question: str, expected: tuple[Route, str]
) -> None:
    llm = FakeLLM()
    decision = await RouteQuestion(llm=llm).execute(question, language=Language.BN)
    assert (decision.route, decision.reason) == (expected[0], f"rule: {expected[1]}")
    assert decision.language is Language.BN  # the caller's, whatever the question's language
    assert llm.calls == []


@pytest.mark.parametrize("question", FOR_THE_MODEL)
def test_unclear_questions_are_left_to_the_model(question: str) -> None:
    assert route_by_rule(question) is None


@pytest.mark.parametrize("example", SHOP_EXAMPLES, ids=lambda e: e.key)
def test_shop_data_questions_are_never_sent_elsewhere_by_a_rule(example: object) -> None:
    match = route_by_rule(example.question)  # type: ignore[attr-defined]
    assert match is None or match[0] is Route.SQL


@pytest.mark.parametrize("route", list(Route))
async def test_the_model_decides_the_rest(route: Route) -> None:
    llm = FakeLLM([choice(str(route), " needs the policy ")])
    question = "Can I still cancel order ORD-100001?"
    decision = await RouteQuestion(llm=llm).execute(question, language=Language.EN)

    assert (decision.route, decision.reason) == (route, "needs the policy")
    assert decision.language is Language.EN
    [[system, user]] = llm.calls
    assert system.role == "system"
    for name in Route:
        assert f'"{name}"' in system.content
    assert (user.role, user.content) == ("user", f"<message>\n{question}\n</message>")


async def test_a_missing_reason_is_filled_in() -> None:
    llm = FakeLLM([choice("rag", "  ")])
    decision = await RouteQuestion(llm=llm).execute("Warranty?", language=Language.EN)
    assert decision.reason == "model"


@pytest.mark.parametrize("error", [LLMUnavailable("x"), RateLimited("x"), LLMOutputInvalid("x")])
async def test_model_errors_fall_back_to_the_documents(error: DomainError) -> None:
    llm = FailingLLM(error)
    decision = await RouteQuestion(llm=llm).execute("Warranty?", language=Language.BN)
    assert decision.route is Route.RAG
    assert decision.reason == f"fallback: {type(error).__name__}"
    assert decision.language is Language.BN
