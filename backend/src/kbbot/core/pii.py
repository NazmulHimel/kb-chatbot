"""Mask personal data (e-mails, phone numbers, card numbers) before text is logged.

Used by the logging pipeline (:mod:`kbbot.core.logging`), so every log line is masked, the
questions users type included. Digits may be ASCII or Bangla (``০১৭...``): ``\\d`` matches
both, and the fixed digits of the phone patterns list both forms.

The patterns lean towards masking: a 13-19 digit run is treated as a card number whether or
not it passes the Luhn check, because a log line loses little from an over-masked number.
Dates, times, prices and order numbers (``ORD-100001``) are left alone.
"""

from __future__ import annotations

import re

EMAIL_MASK = "[email]"
PHONE_MASK = "[phone]"
CARD_MASK = "[card]"

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.UNICODE)
# 13-19 digits, optionally grouped by single spaces or dashes (4-4-4-4, 4-6-5, ...).
_CARD = re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])")
# Bangladeshi mobiles: 01[3-9]XXXXXXXX, or +880 / 880 then 1[3-9]XXXXXXXX, with optional
# separators in the usual places (01712-345678, +880 1712 345 678).
_BD_PHONE = re.compile(
    r"(?<!\d)(?:\+?[8৮][8৮][0০][ -]?|[0০])[1১][3-9৩-৯]\d{2}[ -]?\d{3}[ -]?\d{3}(?!\d)"
)
# Other international numbers must start with "+", so dates such as 2026-12-01 never match.
_INTL_PHONE = re.compile(r"(?<![\w+])\+\d{1,3}[ -]?\(?\d{1,4}\)?(?:[ -]?\d){5,11}(?!\d)")


def mask_pii(text: str) -> str:
    """``text`` with e-mail addresses, phone numbers and card numbers replaced by markers."""
    if not text:
        return text
    text = _EMAIL.sub(EMAIL_MASK, text)
    text = _BD_PHONE.sub(PHONE_MASK, text)  # before cards: 8801712345678 has 13 digits
    text = _INTL_PHONE.sub(PHONE_MASK, text)
    return _CARD.sub(CARD_MASK, text)
