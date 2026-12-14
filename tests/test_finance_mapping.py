"""Phase 2.1 regression: financial field mapping (Deposit/To Pay split).

The confirmed defect mapped Deposit TOTAL into the Deposit-Cash input and
To Pay TOTAL into To Pay-Cash. These tests pin the UI mapping, the server
finance keys, and an end-to-end save/retrieve of all six values.
Distributable — synthetic values only.
"""
from __future__ import annotations

import json
import re
import threading
import urllib.request
from pathlib import Path

import pytest

from app.server import _FINANCE_KEYS, create_server

ROOT = Path(__file__).resolve().parent.parent

# input id -> (extraction key, claim save key)
EXPECTED_MAPPING = {
    "depositCash":     ("deposit_cash", "deposit_cash"),
    "depositNonCash":  ("deposit_non_cash", "deposit_non_cash"),
    "depositTotal":    ("deposit", "deposit_total"),
    "toPayCash":       ("to_pay_cash", "to_pay_cash"),
    "toPayNonCash":    ("to_pay_non_cash", "to_pay_non_cash"),
    "toPayTotal":      ("to_pay", "to_pay_total"),
}


def _fields_map() -> dict:
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    rows = re.findall(
        r"\{id:'(\w+)',\s*g:'finance',\s*k:'(\w+)',\s*out:'(\w+)'\}", html)
    return {input_id: (k, out) for input_id, k, out in rows}


def test_ui_finance_fields_mapping():
    mapping = _fields_map()
    for input_id, expected in EXPECTED_MAPPING.items():
        assert mapping.get(input_id) == expected, (
            f"{input_id} must map to {expected}, got {mapping.get(input_id)}")
    # the specific defect: totals must NOT sit in the cash inputs
    assert mapping["depositCash"][0] != "deposit"
    assert mapping["toPayCash"][0] != "to_pay"


def test_total_inputs_exist_for_both_schemes():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    for input_id in EXPECTED_MAPPING:
        assert f'id="{input_id}"' in html, f"missing input {input_id}"
        rw = "rw" + input_id[0].upper() + input_id[1:]
        assert f'id="{rw}"' in html, f"missing input {rw}"
    # clearly labelled totals
    assert "Deposit — Total (₹)" in html
    assert "To Pay — Total (₹)" in html


def test_server_accepts_all_six_finance_keys():
    for key in ("deposit_cash", "deposit_non_cash", "deposit_total",
                "to_pay_cash", "to_pay_non_cash", "to_pay_total"):
        assert key in _FINANCE_KEYS, f"server rejects finance key {key}"


@pytest.fixture(scope="module")
def server():
    srv = create_server(port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


def test_financial_summary_receives_totals_and_cash_fields(server):
    """saveDraft payload shape -> FinancialSummary deposit_total/to_pay_total
    and the four cash/non-cash fields arrive in their correct fields."""
    base = f"http://127.0.0.1:{server.server_address[1]}"
    payload = {
        "scheme": "cghs",
        "title": "finance mapping regression",
        "finance": {
            "deposit_cash": "29,000.00",
            "deposit_non_cash": "2,600.00",
            "deposit_total": "31,600.00",
            "to_pay_cash": "0.00",
            "to_pay_non_cash": "0.00",
            "to_pay_total": "31,599.00",
        },
    }
    req = urllib.request.Request(
        base + "/api/claims",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        saved = json.loads(resp.read().decode())
    assert saved["saved"], saved
    try:
        with urllib.request.urlopen(
                f"{base}/api/claims/cghs/{saved['claim_id']}",
                timeout=10) as resp:
            stored = json.loads(resp.read().decode())
        fin = stored["finance"]
        assert fin["deposit_cash"] == "29,000.00"
        assert fin["deposit_non_cash"] == "2,600.00"
        assert fin["deposit_total"] == "31,600.00"      # total, not cash
        assert fin["to_pay_cash"] == "0.00"
        assert fin["to_pay_non_cash"] == "0.00"
        assert fin["to_pay_total"] == "31,599.00"       # total, not cash
    finally:
        from app.storage import ClaimStore
        ClaimStore().delete("cghs", saved["claim_id"])
