"""Choose how a question is answered: documents, shop data, both, or small talk.

Keyword rules decide the clear cases without a model call; the model decides the rest.

A rule must be *sure*, because a wrong shortcut cannot be corrected later. "How many" alone
is not enough: "How many orders were delivered?" is a data question, but "How many days do I
have to return an item?" is a policy question. So:

* **small talk:** the whole message is a greeting, thanks or goodbye.
* **order lookup:** an order number, with nothing else or with status words ("where is").
* **aggregate:** a counting or ranking word together with a shop entity ("how many orders").
* The two data rules do not fire if the message also has policy wording ("can I", "how do I",
  "allowed", "fee", "you") or asks several questions: it may need the documents, or both
  sources, and that is for the model to judge. "My" also stops the aggregate rule.

If the model fails, the question goes to the documents (``rag``), which need no model to
search and say so when they have no answer.

The language is decided by the caller from the user's own words (``detect_language``), not
here: the question may be a rewrite, which the model may have phrased in English.
"""

from __future__ import annotations

import re

import structlog
from pydantic import BaseModel, Field

from kbbot.application.chat.text import fold, fold_pattern
from kbbot.core.errors import LLM_ERRORS
from kbbot.core.logging import log_step
from kbbot.domain.models import Language, LLMMessage, Route, RouteDecision, UsageCollector
from kbbot.domain.ports import LLMPort
from kbbot.prompts import render_prompt

log = structlog.get_logger(__name__)

# ORD-100001, ord 100001, ORD১০০০০১ (``\d`` matches Bangla digits too).
_ORDER_NUMBER = fold_pattern(r"(?<![a-z0-9])ord[ -]?\d{4,}(?!\d)")
_ORDER_STATUS = fold_pattern(
    r"\b(status|where|when|track|tracking|arrived?|delivered|shipped|details?|total)\b"
    r"|কোথায়|কবে|অবস্থা|স্ট্যাটাস|ট্র্যাক|পৌঁছা|ডেলিভারি"
)
# Acting on an order usually needs its status *and* the policy.
_ORDER_ACTION = fold_pattern(
    r"\b(cancel|return|refund|exchange|change|replace)|বাতিল|ফেরত|রিফান্ড|পরিবর্তন|বদল"
)
_AGGREGATE = fold_pattern(
    r"\b(how many|number of|count of|total|average|highest|lowest|(best|top)[ -]selling"
    r"|top( \d+)? (products|customers|categories|cities|brands))\b"
    r"|কত|কয়টি|কয়টা|কয়জন|মোট|গড়|সবচেয়ে (বেশি|কম)|সর্বোচ্চ|সর্বনিম্ন"
)
_ENTITY = fold_pattern(
    r"\b(orders?|customers?|products?|sales|sold|revenue|refunds?|returns|payments?|shipments?"
    r"|categor(y|ies)|couriers?|stock)\b"
    r"|অর্ডার|গ্রাহক|কাস্টমার|পণ্য|প্রোডাক্ট|বিক্রি|বিক্রয়|রিফান্ড|পেমেন্ট|ক্যাটাগরি|কুরিয়ার"
)
_POLICY = fold_pattern(
    r"\b(can|could|may|should|must|allowed|need|needed|require[ds]?|limit|maximum|minimum|policy"
    r"|policies|rules?|free|eligible|qualify|options?|time|ratings?|quality|but|you|your|fees?|charges?|costs?|warranty"
    r"|why|explain|days?|hours?|per"
    r"|how (do|does|to|long)|(do|does|did|am|have|will) i)\b"
    r"|দিনের মধ্যে|কত ?দিন|কতক্ষণ|কত সময়|সময় লাগ|লাগে|লাগবে|নিয়ম|নীতি|শর্ত|কিভাবে|কীভাবে|কেন"
    r"|করা যায়|করা যাবে|দেওয়া যায়|দেওয়া যাবে|পারি|পারব|চার্জ|ফি |খরচ|দাম|মূল্য"
    r"|ফ্রি|উপায়|দিতে হবে|দিতে হয়|কিন্তু"
)
# The database cannot tell who is asking, so "my" only fits a lookup by order number.
_PERSONAL = fold_pattern(r"\b(i|my|mine)\b|আমার|আমি")
# "in the last 90 days" is a period, not a policy ("within 7 days").
_PERIOD = fold_pattern(
    r"\b(last|past|previous) (\d+ )?(days?|hours?)\b|(গত|শেষ) \d+ ?(দিনের|দিনে|ঘণ্টায়)"
)
_SMALL_TALK = fold_pattern(
    r"hi|hello|hey|hi there|hello there|hey there|good (morning|afternoon|evening|night)"
    r"|salam|(as)?salamu? ?(alaikum|walaikum)|assalamu alaikum|how are you"
    r"|thanks|thank you|thanks a lot|thank you (so|very) much|many thanks|bye|goodbye"
    r"|ok thanks|okay thanks|ok thank you|okay thank you"
    r"|হাই|হ্যালো|সালাম|আসসালামু আলাইকুম|নমস্কার|শুভ (সকাল|সন্ধ্যা|রাত্রি)"
    r"|কেমন আছ|কেমন আছো|কেমন আছেন|ধন্যবাদ|অনেক ধন্যবাদ|আপনাকে ধন্যবাদ|বিদায়"
)
_PUNCTUATION = re.compile(r"[^\w\s\u0980-\u09FF]|[।_]")


class RouteChoice(BaseModel):
    """What the model returns for the ``route`` prompt."""

    route: Route
    reason: str = Field(default="", description="A few words")


def route_by_rule(question: str) -> tuple[Route, str] | None:
    """The route and the rule that chose it, or None when only the model can tell."""
    text = fold(question)
    if _is_small_talk(text):
        return Route.CHITCHAT, "small_talk"
    if text.count("?") > 1 or _POLICY.search(_PERIOD.sub(" ", text)):
        return None
    if order := _ORDER_NUMBER.search(text):
        rest = _PUNCTUATION.sub(" ", text[: order.start()] + " " + text[order.end() :]).strip()
        lookup = not rest or (_ORDER_STATUS.search(rest) and not _ORDER_ACTION.search(rest))
        return (Route.SQL, "order_number") if lookup else None
    if _AGGREGATE.search(text) and _ENTITY.search(text) and not _PERSONAL.search(text):
        return Route.SQL, "aggregate"
    return None


def _is_small_talk(text: str) -> bool:
    """Every part of the message, split at punctuation, is a greeting or a thank you."""
    parts = [" ".join(p.split()) for p in _PUNCTUATION.split(text)]
    said = [p for p in parts if p]
    return bool(said) and all(_SMALL_TALK.fullmatch(p) for p in said)


class RouteQuestion:
    """Pick the answer path for a standalone question."""

    def __init__(self, *, llm: LLMPort) -> None:
        self._llm = llm

    async def execute(
        self, question: str, *, language: Language, usage: UsageCollector | None = None
    ) -> RouteDecision:
        """``language`` is that of the user's original message; it is passed through."""
        if match := route_by_rule(question):
            route, rule = match
            decision = RouteDecision(route=route, reason=f"rule: {rule}", language=language)
        else:
            decision = await self._ask(question.strip(), language, usage)
        log.info("chat.route", route=str(decision.route), by_rule=match is not None)
        return decision

    async def _ask(
        self, question: str, language: Language, usage: UsageCollector | None
    ) -> RouteDecision:
        messages = [
            LLMMessage("system", render_prompt("route")),
            LLMMessage("user", render_prompt("route_input", question=question)),
        ]
        try:
            with log_step("chat.route_model"):
                choice = await self._llm.complete_json(
                    messages, RouteChoice, temperature=0.0, usage=usage
                )
        except LLM_ERRORS as exc:
            log.warning("chat.route_failed", error=type(exc).__name__)
            reason = f"fallback: {type(exc).__name__}"
            return RouteDecision(route=Route.RAG, reason=reason, language=language)
        reason = choice.reason.strip() or "model"
        return RouteDecision(route=choice.route, reason=reason, language=language)
