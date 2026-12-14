"""Private-source finance mapping test: the four cash/non-cash fields and the
two totals on all five original bills (workspace only — not distributed).
"""
from __future__ import annotations

import re

import pytest

from app.money import parse_money

MONEY_RE = re.compile(r"^[\d,]+\.\d{2}$")

# Exact printed values from the source bills (private inputs).
EXPECTED = {
    "35394.pdf": {
        "deposit_cash": "0.00", "deposit_non_cash": "23,831.00",
        "deposit": "23,831.00",
        "to_pay_cash": "0.00", "to_pay_non_cash": "0.00", "to_pay": "23,830.00",
    },
    "39538(1).pdf": {
        "deposit_cash": "29,000.00", "deposit_non_cash": "2,600.00",
        "deposit": "31,600.00",
        "to_pay_cash": "0.00", "to_pay_non_cash": "0.00", "to_pay": "31,599.00",
    },
    "43252.pdf": {
        "deposit_cash": "0.00", "deposit_non_cash": "7,461.00",
        "deposit": "7,461.00",
        "to_pay_cash": "0.00", "to_pay_non_cash": "0.00", "to_pay": "7,461.00",
    },
    "43514.pdf": {
        "deposit_cash": "0.00", "deposit_non_cash": "22,501.00",
        "deposit": "22,501.00",
        "to_pay_cash": "0.00", "to_pay_non_cash": "0.00", "to_pay": "22,501.00",
    },
    "44061.pdf": {
        "deposit_cash": "25,000.00", "deposit_non_cash": "73,206.00",
        "deposit": "98,206.00",
        "to_pay_cash": "0.00", "to_pay_non_cash": "0.00", "to_pay": "98,168.00",
    },
}

SIX = ("deposit_cash", "deposit_non_cash", "deposit",
       "to_pay_cash", "to_pay_non_cash", "to_pay")


def test_six_finance_fields_exact_on_all_bills(bills):
    for name, exp in EXPECTED.items():
        r = bills[name]
        for key in SIX:
            ev = r.finance_fields.get(key)
            assert ev is not None and ev.value is not None, (name, key)
            assert ev.value == exp[key], (name, key, ev.value, exp[key])
            assert MONEY_RE.match(ev.value), (name, key, ev.value)


def test_printed_raw_lines_contain_their_split_values(bills):
    """Cash/NonCash/total must all come from the same printed line — never
    derived by arithmetic."""
    for name in EXPECTED:
        ff = bills[name].finance_fields
        for prefix in ("deposit", "to_pay"):
            ev = ff[prefix]
            assert f"Cash:{ff[prefix + '_cash'].value}" in ev.raw, (name, prefix)
            assert f"NonCash:{ff[prefix + '_non_cash'].value}" in ev.raw, \
                (name, prefix)
            assert ev.raw.rstrip().endswith(ev.value), (name, prefix)


def test_cash_plus_noncash_equals_printed_total(bills):
    """Deposit line consistency on the printed source (no values adjusted).

    Only Deposit is asserted: on these bills the printed `To Pay` line shows
    `Cash:0.00, NonCash:0.00` next to a non-zero printed total — a printed
    property of the source itself. It is extracted verbatim (exact test above)
    and never 'corrected' by arithmetic.
    """
    for name in EXPECTED:
        ff = bills[name].finance_fields
        cash = parse_money(ff["deposit_cash"].value)
        noncash = parse_money(ff["deposit_non_cash"].value)
        total = parse_money(ff["deposit"].value)
        assert cash + noncash == total, name
        # To Pay: parenthetical split is verbatim, NOT assumed to sum
        assert ff["to_pay_cash"].value == "0.00", name
        assert ff["to_pay_non_cash"].value == "0.00", name


def test_financial_summary_receives_correct_fields(bills):
    for name in EXPECTED:
        r = bills[name]
        assert r.finance is not None, name
        exp = EXPECTED[name]
        assert r.finance.deposit_cash == parse_money(exp["deposit_cash"]), name
        assert r.finance.deposit_non_cash == parse_money(exp["deposit_non_cash"]), name
        assert r.finance.deposit_total == parse_money(exp["deposit"]), name
        assert r.finance.to_pay_cash == parse_money(exp["to_pay_cash"]), name
        assert r.finance.to_pay_non_cash == parse_money(exp["to_pay_non_cash"]), name
        assert r.finance.to_pay_total == parse_money(exp["to_pay"]), name
