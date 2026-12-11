"""Phase 1 test: monetary precision (Decimal / integer paise only)."""
from decimal import Decimal

import pytest

from app.money import (
    add_paise,
    from_paise,
    money_str,
    parse_money,
    quantize_paise,
    to_paise,
)


def test_parse_printed_bill_values():
    assert parse_money("1,551,853.00") == Decimal("1551853.00")
    assert parse_money("1,152,239.31") == Decimal("1152239.31")
    assert parse_money("23,830.11") == Decimal("23830.11")
    assert parse_money("₹ 7,461.00") == Decimal("7461.00")
    assert parse_money("0.00") == Decimal("0.00")


def test_malformed_money_rejected_not_guessed():
    for bad in ("", "abc", "12,34.5.6", "1.5a", None):
        with pytest.raises((ValueError, TypeError)):
            parse_money(bad)


def test_paise_roundtrip_exact():
    for printed in ("1,551,853.00", "1,551,852.53", "0.00", "23,830.11", "-38.00"):
        value = parse_money(printed)
        assert from_paise(to_paise(value)) == value
        assert isinstance(to_paise(value), int)


def test_no_floats_in_arithmetic():
    # the classic float trap: 0.1 + 0.2 != 0.3 in floats, must be exact here
    assert add_paise(Decimal("0.10"), Decimal("0.20")) == Decimal("0.30")
    # audit figure: 12 printed CGHS department amounts of bill 35394
    dept_amounts = [
        "29,800.00", "13,273.38", "23,800.00", "36,720.00", "84,167.00",
        "1,152,239.31", "48,087.00", "19,845.00", "6,704.84", "7,370.00",
        "15,246.00", "114,600.00",
    ]
    total = add_paise(*(parse_money(v) for v in dept_amounts))
    assert total == Decimal("1551852.53")          # paise-exact
    printed = parse_money("1,551,853.00")           # printed rounded value
    assert total != printed                          # difference is PRESERVED, not corrected
    assert money_str(total) == "1,551,852.53"


def test_quantize_half_up_to_paise():
    assert quantize_paise(Decimal("1.005")) == Decimal("1.01")
    assert quantize_paise(Decimal("1.004")) == Decimal("1.00")
    assert quantize_paise(Decimal("7460.9")) == Decimal("7460.90")


def test_money_str_matches_bill_format():
    assert money_str(Decimal("3349069")) == "3,349,069.00"
    assert money_str(Decimal("-38")) == "-38.00"


def test_to_paise_rejects_sub_paise():
    with pytest.raises(ValueError):
        to_paise(Decimal("0.005"))
