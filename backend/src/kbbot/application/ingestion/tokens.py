"""Token counting for chunk sizes, without a tokenizer dependency in the application layer."""

from __future__ import annotations

import re
from typing import Protocol

# Words keep Bangla vowel signs (plain \w splits "ফেরত" at the sign); the danda "।" is outside
# the Bengali block, so it counts as punctuation like "." does.
_TOKEN = re.compile(r"[\w\u0980-\u09FF]+|[^\w\s\u0980-\u09FF]")
_LATIN_CHARS_PER_TOKEN = 4
_OTHER_CHARS_PER_TOKEN = 3


class TokenCounter(Protocol):
    """Counts model tokens in a text (a real tokenizer can implement this later)."""

    def count(self, text: str) -> int:
        """Number of tokens ``text`` would use."""
        ...


class ApproxTokenCounter:
    """Estimates subword tokens of a multilingual model such as bge-m3 (XLM-R tokenizer).

    Each punctuation mark is one token; a word is one token per ~4 characters for ASCII and
    per ~3 code points for other scripts (Bangla words split into more pieces). It errs on
    the high side, so chunks stay within the model's limits.
    """

    def count(self, text: str) -> int:
        total = 0
        for match in _TOKEN.finditer(text):
            token = match.group()
            per_token = _LATIN_CHARS_PER_TOKEN if token.isascii() else _OTHER_CHARS_PER_TOKEN
            total += -(-len(token) // per_token)  # ceiling division
        return total
