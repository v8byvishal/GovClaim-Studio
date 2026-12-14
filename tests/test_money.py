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
    # synthetic printed formats only — no real bill figures in distributable tests
    assert parse_money("9,876,543.21") == Decimal("9876543.21")
    assert parse_money("555,555.55") == Decimal("555555.55")
    assert parse_money("23,456.78") == Decimal("23456.78")
    assert parse_money("₹ 8,765.00") == Decimal("8765.00")
    assert parse_money("0.00") == Decimal("0.00")


def test_malformed_money_rejected_not_guessed():
    for bad in ("", "abc", "12,34.5.6", "1.5a", None):
        with pytest.raises((ValueError, TypeError)):
            parse_money(bad)


def test_paise_roundtrip_exact():
    for printed in ("9,876,543.21", "9,876,543.17", "0.00", "23,456.78", "-12.00"):
        value = parse_money(printed)
        assert from_paise(to_paise(value)) == value
        assert isinstance(to_paise(value), int)


def test_no_floats_in_arithmetic():
    # the classic float trap: 0.1 + 0.2 != 0.3 in floats, must be exact here
    assert add_paise(Decimal("0.10"), Decimal("0.20")) == Decimal("0.30")
    # synthetic 12-department printed amounts (same structural scenario as the
    # audited bills: paise-exact sum vs rupee-rounded printed total)
    dept_amounts = [
        "10,000.00", "5,555.55", "23,800.00", "36,720.00", "84,167.00",
        "555,555.53", "48,087.00", "19,845.00", "6,704.84", "7,370.00",
        "15,246.00", "114,600.00",
    ]
    total = add_paise(*(parse_money(v) for v in dept_amounts))
    assert total == Decimal("927650.92")            # paise-exact
    printed = parse_money("927,651.00")             # printed rounded value
    assert total != printed                          # difference is PRESERVED, not corrected
    assert money_str(total) == "927,650.92"


def test_quantize_half_up_to_paise():
    assert quantize_paise(Decimal("1.005")) == Decimal("1.01")
    assert quantize_paise(Decimal("1.004")) == Decimal("1.00")
    assert quantize_paise(Decimal("7460.9")) == Decimal("7460.90")


def test_money_str_matches_bill_format():
    assert money_str(Decimal("1234567")) == "1,234,567.00"
    assert money_str(Decimal("-12")) == "-12.00"


def test_to_paise_rejects_sub_paise():
    with pytest.raises(ValueError):
        to_paise(Decimal("0.005"))
