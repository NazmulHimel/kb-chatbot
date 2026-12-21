import pytest

from kbbot.core.pii import mask_pii

MASKED = {
    "mail me at rahim.k+shop@gmail.com now": "mail me at [email] now",
    "Rahim@Example.COM.BD": "[email]",
    "call 01712345678": "call [phone]",
    "call 01712-345678 or +880 1712 345 678": "call [phone] or [phone]",
    "8801712345678": "[phone]",
    "০১৭১২৩৪৫৬৭৮ এ ফোন দিন": "[phone] এ ফোন দিন",  # Bangla digits
    "+৮৮০১৯১২৩৪৫৬৭৮": "[phone]",
    "+44 20 7946 0958": "[phone]",
    "+1 (415) 555-2671": "[phone]",
    "card 4111 1111 1111 1111 exp": "card [card] exp",
    "4111-1111-1111-1111": "[card]",
    "4111111111111111": "[card]",
    "amex 3782 822463 10005": "amex [card]",
    "a@b.co, 01812345678, 5500 0000 0000 0004": "[email], [phone], [card]",
}

KEPT = [
    "order ORD-100001 on 2026-12-01 at 14:30 cost 2,400 BDT",
    "between 2025-01-01 and 2026-12-31",
    "tracking RX123456789BD",
    "orders 1234567 and 7654321",
    "price 12000000000 taka",
    "01234567890",  # not a mobile prefix
    "a@b",
    "",
    "আমার অর্ডার কোথায়?",
]


@pytest.mark.parametrize(("text", "expected"), MASKED.items())
def test_personal_data_is_masked(text: str, expected: str) -> None:
    assert mask_pii(text) == expected


@pytest.mark.parametrize("text", KEPT)
def test_other_numbers_are_kept(text: str) -> None:
    assert mask_pii(text) == text


@pytest.mark.parametrize(
    "identifier",
    [
        "01a2992f-c4b3-73c9-ad12-34567890123d",  # 13+ digits in a row, as in a card number
        "01a2992f-1111-7222-8333-444455556666",
        "aaaaaaaa-bbbb-7ccc-8ddd-e01712345678",  # ends like a phone number
    ],
)
def test_ids_stay_readable(identifier: str) -> None:
    path = f"/api/v1/conversations/{identifier}"
    assert mask_pii(path) == path
    assert mask_pii(f"{identifier} 4111-1111-1111-1111") == f"{identifier} [card]"
