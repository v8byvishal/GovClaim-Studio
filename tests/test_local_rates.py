"""Phase 9.5 Section B focused tests 5–7 — Local Rates:
zero rate → PASS-THROUGH, positive rate → FIXED qty × rate (Decimal /
integer paise), and strict CGHS ↔ Railway code-book isolation.

Both code books start EMPTY (no seeded example codes); every store is
tmp-isolated via env overrides.
"""
from __future__ import annotations

import os
from decimal import Decimal

import pytest

from app import local_rates
from app.local_rates import (LocalRateError, add_entry, apply_rate,
                             list_entries)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    path = tmp_path / "local_rates.json"
    monkeypatch.setenv("GOVCLAIM_LOCAL_RATES_PATH", str(path))
    yield path
    # both books start empty for every test — nothing is seeded
    if path.exists():
        path.unlink()


def test_local_rate_zero_is_pass_through_preserving_source():
    # books start empty (no example codes shipped)
    assert list_entries("cghs") == []
    assert list_entries("railway") == []

    entry = add_entry("cghs", "LOC-PASS", "Local pass-through supply",
                      "0", reason="hospital-local code")
    assert entry["rate"] == "0.00"
    assert entry["rate_type"] == "pass_through"
    assert entry["status"] == "active"

    decision = apply_rate("cghs", "LOC-PASS",
                          source_rate="54.30", qty="2",
                          source_amount="108.60")
    assert decision["found"] is True
    assert decision["mode"] == "pass_through"
    # ORIGINAL source rate and amount preserved separately
    assert decision["original_source_rate"] == "54.30"
    assert decision["original_source_amount"] == "108.60"
    # pass-through carries the source forward unchanged → difference 0
    assert decision["applied_rate"] == "54.30"
    assert decision["calculated_amount"] == "108.60"
    assert decision["difference"] == "0.00"


def test_local_rate_positive_is_fixed_qty_times_rate():
    entry = add_entry("cghs", "LOC-FIX", "Fixed-price dressing",
                      "25.50", reason="negotiated local rate")
    assert entry["rate_type"] == "fixed"

    decision = apply_rate("cghs", "LOC-FIX",
                          source_rate="40.00", qty="3",
                          source_amount="100.00")
    assert decision["mode"] == "fixed"
    assert decision["applied_rate"] == "25.50"
    # Decimal/integer paise: 3 × 25.50 = 76.50 (never float drift)
    assert decision["calculated_amount"] == "76.50"
    assert Decimal(decision["calculated_amount"]) == \
        Decimal("25.50") * Decimal("3")
    # original source values stay beside the calculation, with the
    # difference made explicit — never silently overwritten
    assert decision["original_source_rate"] == "40.00"
    assert decision["original_source_amount"] == "100.00"
    assert decision["difference"] == "-23.50"

    # unknown code → found False, source untouched
    unknown = apply_rate("cghs", "NOPE", source_rate="9.99", qty="1",
                         source_amount="9.99")
    assert unknown["found"] is False
    assert unknown["original_source_rate"] == "9.99"

    # negative rates are refused (no silent clamp)
    with pytest.raises(LocalRateError):
        add_entry("cghs", "LOC-BAD", "Bad rate", "-5",
                  reason="should fail")


def test_cghs_and_railway_local_books_are_isolated():
    # separate codes, separate books — never cross-available
    add_entry("cghs", "ISO-1", "CGHS only local code", "10.00",
              reason="cghs book")
    add_entry("railway", "ISO-2", "Railway only local code", "20.00",
              reason="railway book")

    cghs_codes = [e["code"] for e in list_entries("cghs")]
    railway_codes = [e["code"] for e in list_entries("railway")]
    assert cghs_codes == ["ISO-1"]
    assert railway_codes == ["ISO-2"]
    assert "ISO-2" not in cghs_codes and "ISO-1" not in railway_codes

    # a Railway lookup can never see the CGHS book (and vice versa)
    assert apply_rate("railway", "ISO-1",
                      source_rate="1", qty="1")["found"] is False
    assert apply_rate("cghs", "ISO-2",
                      source_rate="1", qty="1")["found"] is False
    # applying the Railway code uses ONLY the Railway book
    rw = apply_rate("railway", "ISO-2", source_rate="5.00", qty="2",
                    source_amount="15.00")
    assert rw["mode"] == "fixed" and rw["applied_rate"] == "20.00"
    assert rw["calculated_amount"] == "40.00"

    # duplicate codes are refused WITHIN a scheme, allowed across
    with pytest.raises(LocalRateError):
        add_entry("cghs", "iso-1", "Duplicate within cghs", "11.00",
                  reason="dup")

    # deactivation needs explicit confirmation
    with pytest.raises(LocalRateError):
        local_rates.deactivate_entry("cghs", "ISO-1", confirm=False)
    off = local_rates.deactivate_entry("cghs", "ISO-1", confirm=True,
                                       reason="no longer supplied")
    assert off["status"] == "inactive"
    assert apply_rate("cghs", "ISO-1", source_rate="1",
                      qty="1")["active"] is False
    # history keeps every change
    assert [h["action"] for h in off["history"]] == \
        ["add", "deactivate"]
    # Railway book untouched by the CGHS deactivation
    assert list_entries("railway")[0]["status"] == "active"
