"""Text folding for the keyword rules of the guardrails and the router."""

from __future__ import annotations

import re
import unicodedata

_INVISIBLE = re.compile("[\u00ad\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
_SPACES = re.compile(r"\s+")


# Typography some models add. A non-breaking hyphen in "ORD\u2011100001" looks right but matches
# no order when the number is copied into the next question.
_TYPOGRAPHY = str.maketrans(
    {"\u2010": "-", "\u2011": "-", "\u00a0": " ", "\u202f": " ", "【": "[", "】": "]"}
)


def plain(text: str) -> str:
    """``text`` with plain hyphens, spaces and brackets. Safe on parts of a stream."""
    return text.translate(_TYPOGRAPHY)


def fold(text: str) -> str:
    """The form rules are matched against: NFKC, no invisible characters, one-space gaps,
    case-folded."""
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    return _SPACES.sub(" ", text.casefold()).strip()


def fold_pattern(pattern: str) -> re.Pattern[str]:
    """Compile a rule (written in lower case) for matching folded text.

    NFKC splits য়/ড়/ঢ় into a letter and a nukta, so the rule has to be normalised too.
    """
    return re.compile(unicodedata.normalize("NFKC", pattern))
