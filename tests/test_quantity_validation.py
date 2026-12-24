"""Phase 1.2 — strict payable quantity validation (backend API, bill save,
totals and generated PDFs). No automatic half-day or other adjustment."""
from __future__ import annotations

import io
import json
import threading
import urllib.error
import urllib.request
from decimal import Decimal

import pdfplumber
import pytest

from app.catalogue import CGHSRateCatalogue
from app.money import money_str
from app.pdfgen import (build_claim_pdf, prepare_analyses,
                        validate_finalize)
from app.qty import QuantityValidationError, parse_payable_qty
from app.rates import calculate_procedure_rate
from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    ctx = make_test_context()
    ctx.store = ClaimStore(base_dir=tmp_path_factory.mktemp("qty-claims"))
    srv = create_server(port=0, ctx=ctx)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def _post(path, obj):
        req = urllib.request.Request(
            base + path, data=json.dumps(obj).encode(),
            headers={"Content-Type": "application/json", **auth_headers(base)}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    _post.store = ctx.store
    yield _post
    srv.shutdown()


@pytest.fixture(scope="module")
def catalogue():
    return CGHSRateCatalogue.load()


def _item(code="DP083", qty="2", amount="0.00", sl_no="1"):
    return {
        "department": "Non Invasive Procedure", "section": "payer",
        "sl_no": sl_no, "service_code": code,
        "description_raw": "SYNTHETIC PROCEDURE",
        "item_name": "SYNTHETIC PROCEDURE", "qty": qty,
        "unit_rate": "0.00", "amount": amount, "source_page": 3,
    }


def _extraction(*items):
    return {
        "stats": {"item_count": len(items)},
        "patient": {}, "bill": {}, "finance": {"fields": {}}, "totals": {},
        "source": {"filename": "synthetic_quantity.pdf", "pages": 3,
                   "sha256": "0" * 64},
        "departments": [{"name": "Non Invasive Procedure", "section": "payer",
                         "items": list(items)}],
    }


def _mapping(code="DP083", index=0):
    return {"item_ref": {"dept_index": 0, "item_index": index},
            "hospital_description": "SYNTHETIC PROCEDURE",
            "catalogue_code": code, "status": "approved", "history": []}


VALID_CASES = [
    ("1", "17,100.00"), ("2", "34,200.00"),
    ("1.5", "25,650.00"), ("1.00", "17,100.00"),
]
INVALID_CASES = ["0", "0.00", "-1", "", None, "abc", "1,5", "1e2", "  "]


def test_parse_payable_qty_accepts_explicit_positive_only():
    from decimal import Decimal
    assert parse_payable_qty("1") == Decimal("1")
    assert parse_payable_qty("2") == Decimal("2")
    assert parse_payable_qty("1.5") == Decimal("1.5")
    assert parse_payable_qty(Decimal("0.5")) == Decimal("0.5")
    for bad in INVALID_CASES + [True, False, float("nan"), float("inf")]:
        with pytest.raises(QuantityValidationError):
            parse_payable_qty(bad)


@pytest.mark.parametrize("qty,expected_amount", VALID_CASES)
def test_engine_accepts_valid_quantities(catalogue, qty, expected_amount):
    calc = calculate_procedure_rate(
        catalogue.get("DP083"), ward="general", category="Procedure",
        qty=qty, billed_amount="0.00", approved_mapping=True)
    assert calc["status"] == "calculated"
    assert calc["ward_rate"] == "17,100.00"
    assert calc["calculated_amount"] == expected_amount
    assert calc["difference"] == money_str(
        -Decimal(expected_amount.replace(",", "")))


@pytest.mark.parametrize("qty", INVALID_CASES)
def test_engine_rejects_invalid_quantities(catalogue, qty):
    calc = calculate_procedure_rate(
        catalogue.get("DP083"), ward="general", category="Procedure",
        qty=qty, billed_amount="0.00", approved_mapping=True)
    assert calc["status"] == "quantity_invalid"
    assert calc["calculated_amount"] is None
    assert calc["difference"] is None
    assert "greater than zero" in calc["note"]
    assert "half-day" in calc["note"]


@pytest.mark.parametrize("qty,expected_amount", VALID_CASES[:3])
def test_api_accepts_valid_quantities(client, qty, expected_amount):
    status, d = client("/api/rates/match", {
        "extraction": _extraction(_item(qty=qty)),
        "ward": "general", "rate_mappings": [_mapping()]})
    assert status == 200
    calc = d["items"][0]["calculation"]
    assert calc["status"] == "calculated"
    assert calc["ward_rate"] == "17,100.00"
    assert calc["calculated_amount"] == expected_amount
    assert d["stats"]["ward_calculated"] == 1
    assert d["stats"]["quantity_invalid"] == 0
    assert d["quantity_errors"] == []


@pytest.mark.parametrize("qty", INVALID_CASES)
def test_api_rejects_invalid_quantities(client, qty):
    status, d = client("/api/rates/match", {
        "extraction": _extraction(_item(qty=qty)),
        "ward": "general", "rate_mappings": [_mapping()]})
    assert status == 200
    calc = d["items"][0]["calculation"]
    assert calc["status"] == "quantity_invalid"
    assert calc["calculated_amount"] is None
    assert calc["difference"] is None
    assert "greater than zero" in calc["note"]
    assert d["stats"]["ward_calculated"] == 0
    assert d["stats"]["quantity_invalid"] == 1
    assert len(d["quantity_errors"]) == 1
    assert "greater than zero" in d["quantity_errors"][0]["message"]


@pytest.mark.parametrize("qty", INVALID_CASES)
def test_bill_save_rejects_invalid_procedure_qty(client, qty):
    status, d = client("/api/claims", {
        "scheme": "cghs", "title": "CGHS draft", "ward_category": "general",
        "patient": {}, "bill": {}, "finance": {}, "portal_raw": "",
        "extraction": _extraction(_item(qty=qty)),
        "rate_mappings": [_mapping()]})
    assert status == 400
    assert d["saved"] is False
    assert "quantity" in d["error"].lower()
    assert "greater than zero" in d["error"].lower()


@pytest.mark.parametrize("qty", ["1", "2", "1.5"])
def test_bill_save_accepts_valid_procedure_qty(client, qty):
    status, d = client("/api/claims", {
        "scheme": "cghs", "title": "CGHS draft", "ward_category": "general",
        "patient": {}, "bill": {}, "finance": {}, "portal_raw": "",
        "extraction": _extraction(_item(qty=qty)),
        "rate_mappings": [_mapping()]})
    assert status == 201
    assert d["saved"] is True
    claim = client.store.load("cghs", d["claim_id"])
    assert claim.extraction["departments"][0]["items"][0]["qty"] == qty
    client.store.delete("cghs", d["claim_id"])


def test_rejected_quantity_never_enters_totals_or_generated_pdf(client, catalogue):
    """Defense in depth: even a legacy stored claim with an invalid qty
    cannot be finalized and its rejected line is excluded from totals and
    the generated PDF."""
    claim_dict = {
        "scheme": "cghs", "claim_id": "synthetic_qty_guard", "status": "draft",
        "ward_category": "general", "title": "CGHS draft",
        "patient": {"patient_name": "SYNTHETIC"},
        "bill": {"bill_number": "SYNTH-BILL-1"},
        "finance": {"fields": {}},
        "portal_raw": "", "corrections": [], "duplicate_decisions": [],
        "rate_mappings": [_mapping()],
        "extraction": _extraction(
            _item(qty="1", amount="17100.00", sl_no="1"),
            _item(qty="-BADQTY-", amount="99999.00", sl_no="2")),
    }
    prepared = prepare_analyses(claim_dict, catalogue=catalogue)
    assert prepared["invalid_qty_rows"] == {(0, 1)}
    validation = validate_finalize(claim_dict, prepared)
    assert any(b["code"] == "invalid_procedure_quantity"
               for b in validation["blocking"])

    prepared["validation"] = validation
    pdf_bytes, _ = build_claim_pdf(claim_dict, prepared, mode="preview")
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        text = "\n".join(p.extract_text() or "" for p in pdf.pages)
    assert "17,100.00" in text
    assert "99999.00" not in text
    assert "-BADQTY-" not in text
    assert "rejected quantity" in text.lower()
