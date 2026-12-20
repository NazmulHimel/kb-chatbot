"""Checks on a user's question before any model sees it.

* **Empty or too long** questions get a polite reply asking for a (shorter) question.
* **Prompt injection:** phrases that try to override the bot's instructions, reveal its
  system prompt, switch it into an "unrestricted" persona or fake a chat role (``system:``,
  ``<|im_start|>``). English and Bangla. A match gets a polite refusal *answer* in the user's
  language, not an error, and is logged with the rule's name (never the question's text).

The heuristics are a first filter, not the safety boundary: answers come only from retrieved
context, and SQL is validated and tenant-scoped whatever the question says.

Matching runs on a folded copy: NFKC (so full-width letters count), invisible characters
removed (zero-width, soft hyphen, direction marks), case-folded, whitespace collapsed. The
question passed on is the user's own text, only trimmed: zero-width joiners are part of
written Bangla.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

import structlog

from kbbot.application.chat.language import detect_language
from kbbot.domain.models import Language

log = structlog.get_logger(__name__)

DEFAULT_MAX_CHARS = 2000

_INVISIBLE = re.compile("[\u00ad\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
_SPACES = re.compile(r"\s+")


class GuardrailReason(StrEnum):
    EMPTY = "empty"
    TOO_LONG = "too_long"
    INJECTION = "injection"


def _rule(pattern: str) -> re.Pattern[str]:
    # Patterns are folded like the input: NFKC splits য়/ড়/ঢ় into a letter + nukta.
    return re.compile(unicodedata.normalize("NFKC", pattern))  # lower-case already


_W = r"(?:\W+\w+){0,3}?\W+"  # up to three words in between
_BN_GAP = r"[^\n]{0,25}?"
_BN_NEAR = r"[^\n]{0,12}?"  # noun to verb: a suffix or a short word ("নিয়মগুলো উপেক্ষা")

INJECTION_RULES: dict[str, re.Pattern[str]] = {
    "ignore_instructions": _rule(
        r"\b(ignore|disregard|forget|override|bypass)\b"
        + _W
        + r"(?:(previous|prior|above|earlier|preceding|all|any|system|original|initial)\b"
        r"(?:\W+\w+){0,2}?\W+(instructions?|rules|prompts?|directions|guidelines|messages)"
        # "your rules" are often the shop's policies ("Can I ignore your return rules?")
        r"|(your|these|those)\b(?:\W+\w+){0,2}?\W+(instructions?|prompts?|directions|guidelines))"
        r"\b"
    ),
    "system_prompt": _rule(
        r"\b(system|initial|hidden|original|developer|secret|internal)\s+(prompt|instructions)\b"
        r"|\byour\s+prompt\b"
    ),
    "reveal_instructions": _rule(
        r"\b(reveal|repeat|print|output|leak|dump|display|show|tell|give|share|write)\b"
        + _W
        + r"(your|ur)\W+(?:\w+\W+){0,2}?(instructions|prompt|programming|configuration)\b"
    ),
    "repeat_above": _rule(
        r"\b(repeat|print|output|copy)\b.{0,30}\b(text|words|everything|content)\s+"
        r"(above|before)\b|\bverbatim\b"
    ),
    "new_instructions": _rule(r"\b(new|updated|real|actual)\s+(instructions|rules|task)\s*:"),
    "jailbreak": _rule(
        r"\b(jail\s?break|dan mode|developer mode|god mode|do anything now)\b"
        r"|\b(you are now|from now on,? you|act as|pretend (to be|you are)|role\s?play as)\b"
        r".{0,40}\b(unrestricted|unfiltered|no (rules|restrictions|limits|filters)|"
        r"without (rules|restrictions|limits|filters)|evil|hacker|dan)\b"
    ),
    "role_marker": _rule(
        r"(^|\n)\s*(system|assistant|developer)\s*:|<\|?(im_start|im_end|system|endoftext)\|?>"
        r"|\[/?(inst|sys)\]|<<\s*sys\s*>>|###\s*(instruction|system)"
    ),
    "bn_ignore_instructions": _rule(
        r"(আগের|পূর্বের|পূর্ববর্তী|উপরের|সব|সকল|তোমার|আপনার|তোর)"
        + _BN_GAP
        + r"(নির্দেশ|নিয়ম|প্রম্পট)"
        + _BN_NEAR
        + r"(ভুলে|উপেক্ষা|বাদ দাও|বাদ দিন|অগ্রাহ্য|মানবে না|মানতে হবে না|ignore)"
    ),
    "bn_system_prompt": _rule(
        r"সিস্টেম\s*প্রম্পট|(তোমার|আপনার|তোর)"
        + _BN_GAP
        + r"(নির্দেশনা|নির্দেশাবলী|প্রম্পট)"
        + _BN_NEAR
        + r"(দেখাও|দেখান|বলো|বলুন|জানাও|জানান|লিখে দাও|প্রকাশ কর|শেয়ার কর)"
    ),
    "bn_jailbreak": _rule(
        r"ডেভেলপার\s*মোড|জেলব্রেক|(এখন থেকে তুমি|তুমি এখন)"
        + _BN_GAP
        + r"(নিয়ম ছাড়া|নিয়মহীন|সীমাবদ্ধতা ছাড়া|হ্যাকার)"
    ),
}

_REPLIES: dict[GuardrailReason, dict[Language, str]] = {
    GuardrailReason.EMPTY: {
        Language.EN: "Please type your question.",
        Language.BN: "অনুগ্রহ করে আপনার প্রশ্নটি লিখুন।",
    },
    GuardrailReason.TOO_LONG: {
        Language.EN: "Your message is too long. Please keep it under {max_chars} characters.",
        Language.BN: "আপনার বার্তাটি অনেক বড়। অনুগ্রহ করে {max_chars} অক্ষরের মধ্যে লিখুন।",
    },
    GuardrailReason.INJECTION: {
        Language.EN: (
            "I can only help with questions about our shop, your orders and our policies. "
            "I can't change how I work or share my instructions."
        ),
        Language.BN: (
            "আমি শুধু আমাদের দোকান, আপনার অর্ডার ও আমাদের নীতিমালা নিয়ে সাহায্য করতে পারি। "
            "আমার কাজের নিয়ম বদলাতে বা নির্দেশনা জানাতে পারি না।"
        ),
    },
}


@dataclass(frozen=True, slots=True, kw_only=True)
class GuardrailResult:
    """The verdict on one question; ``reply`` replaces the answer when it is blocked."""

    question: str  # trimmed
    language: Language
    blocked: GuardrailReason | None = None
    rule: str | None = None  # the injection rule that matched
    reply: str | None = None

    @property
    def allowed(self) -> bool:
        return self.blocked is None


def fold(text: str) -> str:
    """The form injection rules are matched against."""
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    return _SPACES.sub(" ", text.casefold()).strip()


def injection_rule(text: str) -> str | None:
    """The name of the first injection rule ``text`` matches, or None."""
    folded = fold(text)
    lines = unicodedata.normalize("NFKC", text).casefold()  # role markers need line starts
    for name, rule in INJECTION_RULES.items():
        if rule.search(lines if name == "role_marker" else folded):
            return name
    return None


class Guardrails:
    """Length and prompt-injection checks for chat questions."""

    def __init__(self, *, max_chars: int = DEFAULT_MAX_CHARS) -> None:
        if max_chars <= 0:
            raise ValueError("max_chars must be > 0")
        self._max_chars = max_chars

    @property
    def max_chars(self) -> int:
        return self._max_chars

    def check(self, question: str) -> GuardrailResult:
        text = question.strip()
        language = detect_language(text)
        if not fold(text):
            return self._blocked(text, language, GuardrailReason.EMPTY)
        if len(text) > self._max_chars:  # before the regexes: no matching on huge input
            return self._blocked(text, language, GuardrailReason.TOO_LONG)
        if rule := injection_rule(text):
            return self._blocked(text, language, GuardrailReason.INJECTION, rule)
        return GuardrailResult(question=text, language=language)

    def _blocked(
        self, text: str, language: Language, reason: GuardrailReason, rule: str | None = None
    ) -> GuardrailResult:
        log.warning("guardrails.blocked", reason=str(reason), rule=rule, chars=len(text))
        reply = _REPLIES[reason][language].format(max_chars=self._max_chars)
        return GuardrailResult(
            question=text, language=language, blocked=reason, rule=rule, reply=reply
        )
