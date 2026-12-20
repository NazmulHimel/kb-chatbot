"""Which language a message is written in (Bangla or English)."""

from __future__ import annotations

import re

from kbbot.domain.models import Language

_BANGLA = re.compile(r"[\u0980-\u09FF]")
_LATIN = re.compile(r"[A-Za-z]")
BANGLA_SHARE = 0.3


def detect_language(text: str) -> Language:
    """Bangla if Bangla letters make up at least 30 % of the letters, else English.

    Mixed messages ("আমার order কোথায়?") count as Bangla; romanised Bangla counts as English.
    """
    bangla = len(_BANGLA.findall(text))
    if not bangla:
        return Language.EN
    latin = len(_LATIN.findall(text))
    return Language.BN if bangla >= BANGLA_SHARE * (bangla + latin) else Language.EN
