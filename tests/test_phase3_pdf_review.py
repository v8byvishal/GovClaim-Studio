"""Phase 3 — hospital bill PDF extraction & explicit review workflow tests.

All PDFs are clearly labelled SYNTHETIC test fixtures generated in memory
(``tests/fixtures/synthetic_bills.py``) — no real patient data, no claim of
universal hospital compatibility, and no OCR support claimed.
"""
from __future__ import annotations

import base64
import http.server
import io
import json
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.extraction import extract_bill
from app.extraction.review import PATIENT_FIELDS, build_review, confirm_review
from app.extraction.sections import LEADING_ORDER, classify_section
from app.server import AppContext, make_handler
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

from fixtures.synthetic_bills import (
    apollo_like_pdf,
    generic_layout_pdf,
    invalid_pdf,
    scanned_image_only_pdf,
)


@pytest.fixture(scope="module")
def ctx():
    return make_test_context()


class _Client:
    """HTTP client against a real in-process server on an ephemeral port."""

    def __init__(self, context):
        self.server = http.server.HTTPServer(("127.0.0.1", 0),
                                             make_handler(context))
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def post(self, route, body):
        req = urllib.request.Request(
            self.base + route,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", **auth_headers(self.base)})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def get(self, route):
        with urllib.request.urlopen(urllib.request.Request(self.base + route, headers=auth_headers(self.base)), timeout=30) as resp:
            return resp.status, resp.read()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def client(ctx):
    c = _Client(ctx)
    yield c
    c.close()


def _b64(pdf: bytes) -> str:
    return base64.b64encode(pdf).decode("ascii")


def _upload_body(pdf: bytes, filename: str = "synthetic.pdf",
                 scheme: str = "cghs") -> dict:
    return {"filename": filename, "data": _b64(pdf), "scheme": scheme}


def _selections(review: dict, *, approve_all_confident: bool = True) -> list:
    out = []
    for it in review["items"]:
        code = it["cghs"].get("suggested_code") if approve_all_confident else None
        out.append({
            "id": it["id"],
            "removed": False,
            "uncertain_marked": it["uncertain_marked"],
            "description": it["description"],
            "qty": it["qty"] or "",
            "approved_code": code,
        })
    return out


# --- 1. Patient fields & missing information -------------------------------

def test_phase3_all_thirteen_patient_fields_evidenced():
    rv = build_review(
        extract_bill(io.BytesIO(apollo_like_pdf()), "cghs", "synthetic.pdf"),
        AppContext().cghs_catalogue, "cghs")
    fields = rv["patient_fields"]
    assert set(fields) == {k for k, _, _ in PATIENT_FIELDS}
    expected = {
        "patient_name": "SYNTHETIC PATIENT", "age": "62Yr 3Mth",
        "sex": "Male", "bill_number": "SYN/BILL/0001", "bpl_status": "BPL",
        "ip_number": "SYN-IP-7001", "uhid": "SYN-UHID-9001",
        "doctor": "SYNTHETIC DOCTOR", "doa": "01-Jan-2026",
        "admission_time": "10:30 AM", "dod": "05-Jan-2026",
        "discharge_time": "11:45 AM", "bill_date": "05-Jan-2026",
    }
    for key, value in expected.items():
        assert fields[key]["value"] == value, key
        assert fields[key]["raw"]
        assert fields[key]["page"] == 1
    assert rv["summary"]["missing_patient_fields"] == 0
    assert rv["confirmed"] is False
    assert rv["confirmation_required"] is True


def test_phase3_missing_patient_fields_never_invented():
    pdf = apollo_like_pdf(include_bpl=False, include_times=False)
    rv = build_review(extract_bill(io.BytesIO(pdf), "cghs", "synthetic.pdf"),
                      AppContext().cghs_catalogue, "cghs")
    fields = rv["patient_fields"]
    assert fields["bpl_status"]["value"] is None
    assert fields["admission_time"]["value"] is None
    assert fields["discharge_time"]["value"] is None
    assert fields["doa"]["value"] == "01-Jan-2026"
    assert fields["dod"]["value"] == "05-Jan-2026"
    assert rv["summary"]["missing_patient_fields"] == 3
    assert all(f["review"] for f in fields.values() if not f["value"])
    assert all(f["value"] is None or f["value"] != ""
               for f in fields.values())


# --- 2. Different layouts, multi-page, headers, multi-line, duplicates -----

def test_phase3_generic_layout_multiline_and_payer_groups():
    rv = build_review(
        extract_bill(io.BytesIO(generic_layout_pdf()), "cghs", "synthetic.pdf"),
        AppContext().cghs_catalogue, "cghs")
    assert rv["extraction"]["source"]["pages"] == 2
    assert [i["government_section"] for i in rv["items"]] == [
        "Ward Charges", "Consultation Charges", "Consumables", "Pharmacy"]
    assert rv["items"][0]["description"] == "Per Day Ward charges"
    assert rv["items"][2]["description"] == (
        "Hydrophobic Foldable IOL Multi Piece Single Piece Aspheric")
    assert rv["items"][2]["raw_text"].count("\n") == 1
    assert rv["items"][3]["payer_section"] == "patient_payable"
    assert rv["items"][1]["source_page"] == 2
    # Repeated running headers on page 2 never became items.
    assert all("SYNTHETIC GENERIC PATIENT" not in i["description"]
               for i in rv["items"])


def test_phase3_multipage_repeated_header_and_duplicate_source_rows():
    pdf = apollo_like_pdf(duplicate_row=True, multiline=True)
    ext = extract_bill(io.BytesIO(pdf), "cghs", "synthetic.pdf")
    assert ext.to_dict()["source"]["pages"] == 3
    rv = build_review(ext, AppContext().cghs_catalogue, "cghs")
    urines = [i for i in rv["items"] if "Urine Routine" in i["description"]]
    assert len(urines) == 2  # duplicate source row preserved for human review
    assert all(i["source_page"] == 3 for i in urines)
    assert all(i["raw_text"] and i["source_page"] for i in rv["items"])
    icu = [i for i in rv["items"] if i["government_section"] == "ICU / HDU"][0]
    assert "SYNTHETIC CONTINUATION" in icu["raw_text"]


# --- 3. Line-item evidence, qty/rate/amount & section classification -------

def test_phase3_hospital_values_are_evidence_not_claim_amounts():
    rv = build_review(
        extract_bill(io.BytesIO(apollo_like_pdf()), "cghs", "synthetic.pdf"),
        AppContext().cghs_catalogue, "cghs")
    icu = [i for i in rv["items"] if i["government_section"] == "ICU / HDU"][0]
    assert icu["hospital_rate"] == "5400.00"
    assert icu["hospital_amount"] == "10800.00"
    assert icu["qty"] == "2"
    assert icu["hospital_code"] == "76085"
    assert icu["source_department"] == "ICU"
    assert icu["source_page"] == 2
    assert "ICU/CCU" in icu["raw_text"]
    assert icu["cghs"]["approved_code"] is None
    assert icu["cghs"]["pending"] is True


@pytest.mark.parametrize("dept,desc,expected", [
    ("ICU", "ICU/CCU/PICU/MICU/HDU", "ICU / HDU"),
    ("HDU", "High Dependency Unit", "ICU / HDU"),
    ("Ward Charges", "Per Day Ward charges", "Ward Charges"),
    ("Room Rent", "Room Rent per day", "Ward Charges"),
    ("Consultation", "Consultation for Inpatients", "Consultation Charges"),
    ("Laboratory", "Urine Routine- pH", "Investigations"),
    ("Pharmacy", "SYNTHETIC TABLET 500MG", "Pharmacy"),
    ("Consumables", "Hydrophobic Foldable IOL", "Consumables"),
    ("Cath Lab", "Coronary Angiography", "Cathlab / OT"),
    ("OT Charges", "Operation Theatre charges", "Cathlab / OT"),
    ("Miscellaneous", "SYNTHETIC MISC CHARGE", "Other Hospital Charges"),
])
def test_phase3_section_classifier(dept, desc, expected):
    assert classify_section(dept, desc)["section"] == expected


def test_phase3_room_rent_not_assumed_ward_and_icu_items_not_merged():
    ambiguous = classify_section("Room Rent", "ICU Room Rent per day")
    assert ambiguous["review"] is True  # flagged, never assumed Ward Charges
    assert ambiguous["section"] == "Other Hospital Charges"
    rv = build_review(
        extract_bill(io.BytesIO(apollo_like_pdf()), "cghs", "synthetic.pdf"),
        AppContext().cghs_catalogue, "cghs")
    icu = [i for i in rv["items"] if i["government_section"] == "ICU / HDU"]
    pharmacy = [i for i in rv["items"] if i["government_section"] == "Pharmacy"]
    assert len(icu) == 1 and len(pharmacy) == 1
    assert icu[0]["id"] != pharmacy[0]["id"]
    # ICU accommodation and pharmacy/consumables stay separate sections.
    assert set(LEADING_ORDER[:3]) == {
        "ICU / HDU", "Ward Charges", "Consultation Charges"}


def test_phase3_ordered_government_sections_keep_source_order():
    rv = build_review(
        extract_bill(io.BytesIO(generic_layout_pdf()), "cghs", "synthetic.pdf"),
        AppContext().cghs_catalogue, "cghs")
    by_id = {i["id"]: i for i in rv["items"]}
    ordered = [by_id[i] for i in rv["ordered_item_ids"]]
    assert [x["government_section"] for x in ordered] == [
        "Ward Charges", "Consultation Charges", "Consumables", "Pharmacy"]
    assert [(x["dept_index"], x["item_index"]) for x in ordered] == sorted(
        (x["dept_index"], x["item_index"]) for x in ordered)


# --- 4. CGHS catalogue matching & unmapped codes ---------------------------

def test_phase3_cghs_candidates_never_auto_approved():
    rv = build_review(
        extract_bill(io.BytesIO(generic_layout_pdf()), "cghs", "synthetic.pdf"),
        AppContext().cghs_catalogue, "cghs")
    assert rv["cghs_catalogue_count"] == 2594
    ward = [i for i in rv["items"] if i["government_section"] == "Ward Charges"][0]
    assert ward["cghs"]["status"] == "matched"
    assert ward["cghs"]["suggested_code"] == "WC001"
    assert ward["cghs"]["approved_code"] is None
    assert ward["cghs"]["pending"] is True
    cons = [i for i in rv["items"] if i["government_section"] == "Consumables"][0]
    # Full recovered multi-line description matches IMOP05 as an unapproved
    # hint; its GST-worded master cell blocks any calculated rate.
    assert cons["cghs"]["status"] == "matched"
    assert cons["cghs"]["suggested_code"] == "IMOP05"
    assert cons["cghs"]["approved_code"] is None
    assert cons["cghs"]["pending"] is True


def test_phase3_unmapped_items_stay_pending_without_code():
    rv = build_review(
        extract_bill(io.BytesIO(generic_layout_pdf()), "cghs", "synthetic.pdf"),
        AppContext().cghs_catalogue, "cghs")
    sels = _selections(rv)
    for s in sels:
        s["approved_code"] = None
    out = confirm_review(rv, sels, scheme="cghs", ward="semi",
                         catalogue=AppContext().cghs_catalogue, confirmed=True)
    assert out["code_rows"] == []
    assert len(out["unmapped_items"]) == 2
    assert len(out["manual_items"]) == 2  # pharmacy + consumables annexures
    assert out["bill"]["totals"]["scheme_claimable"] == "0.00"
    assert out["bill"]["totals"]["patient_payable"] == "625.00"


# --- 5. Explicit confirmation gate, corrections & annexures ----------------

def test_phase3_confirmation_required_before_anything_loads(client, ctx):
    ctx.workspace = {"cghs": {}, "railway": {}}
    body = _upload_body(generic_layout_pdf(), "synthetic_generic.pdf")
    status, rv = client.post("/api/extract/review", body)
    assert status == 200
    assert rv["confirmed"] is False
    assert rv["confirmation_required"] is True
    assert ctx.workspace["cghs"] == {}

    status, err = client.post("/api/extraction/confirm", {
        **body, "confirmed": False, "selections": _selections(rv)})
    assert status == 400
    assert err["confirmation_required"] is True
    assert ctx.workspace["cghs"] == {}


def test_phase3_explicit_transfer_rates_annexures_and_corrections(client, ctx):
    ctx.workspace = {"cghs": {}, "railway": {}}
    body = _upload_body(generic_layout_pdf(), "synthetic_generic.pdf")
    status, rv = client.post("/api/extract/review", body)
    assert status == 200
    sels = _selections(rv)
    # Reviewer removes the consultation row and corrects a description.
    sels[1]["removed"] = True
    sels[0]["description"] = "Corrected Ward Charges"
    sels[0]["corrections"] = [{
        "field": "item:d2i0.description",
        "original": "Per Day Ward charges",
        "value": "Corrected Ward Charges"}]
    status, out = client.post("/api/extraction/confirm", {
        **body, "confirmed": True, "ward_category": "semi",
        "source_sha256": rv["source_sha256"], "selections": sels,
        "patient_corrections": [{
            "field": "patient_name", "original": "SYNTHETIC GENERIC PATIENT",
            "value": "CORRECTED SYNTHETIC PATIENT"}]})
    assert status == 200, out
    assert out["loaded_into_active_bill"] is True
    assert [r["code"] for r in out["code_rows"]] == ["WC001"]
    row = out["code_rows"][0]
    assert row["original_description"] == "Per Day Ward charges"
    assert row["description"] == "Corrected Ward Charges"
    assert row["mapping_history"][0]["approved_code"] == "WC001"
    assert row["mapping_history"][0]["source_page"] == 2
    assert row["mapping_history"][0]["raw_text"]
    # Direct workbook rate × explicit qty, no multiplier.
    assert row["qty"] == "2"
    assert out["bill"]["rows"][0]["ward_rate"] == "3,000.00"
    assert out["bill"]["totals"]["scheme_claimable"] == "6,000.00"
    # Annexures separate; source hospital amounts excluded from claimable total.
    assert [(m["department"], m["name"]) for m in out["manual_items"]] == [
        ("Consumables", "Hydrophobic Foldable IOL Multi Piece Single Piece Aspheric"),
        ("Pharmacy", "Synthetic Pharmacy Tablet")]
    assert out["bill"]["totals"]["patient_payable"] == "625.00"
    assert out["bill"]["totals"]["bill_total"] == "6,625.00"
    # Correction history preserves original → corrected, page and timestamp.
    hist = out["corrections"]
    assert any(c["field"] == "patient_name" and
               c["original"] == "SYNTHETIC GENERIC PATIENT" and
               c["value"] == "CORRECTED SYNTHETIC PATIENT" and c["source_page"] == 1
               for c in hist)
    assert any(c["field"] == "item:d2i0.description" and
               c["original"] == "Per Day Ward charges" and
               c["value"] == "Corrected Ward Charges" and c["source_page"] == 2
               for c in hist)
    assert all(c.get("at") and "revision" in c for c in hist)
    assert ctx.workspace["cghs"]["code_rows"] == out["code_rows"]


def test_phase3_sha_change_and_bad_code_rejected(client, ctx):
    ctx.workspace = {"cghs": {}, "railway": {}}
    body = _upload_body(generic_layout_pdf(), "synthetic_generic.pdf")
    _, rv = client.post("/api/extract/review", body)
    sels = _selections(rv)
    status, err = client.post("/api/extraction/confirm", {
        **body, "confirmed": True, "source_sha256": "0" * 64,
        "selections": sels})
    assert status == 400 and "SHA-256" in err["error"]
    assert ctx.workspace["cghs"] == {}

    sels[0]["approved_code"] = "ZZZ999"
    status, err = client.post("/api/extraction/confirm", {
        **body, "confirmed": True, "source_sha256": rv["source_sha256"],
        "selections": sels})
    assert status == 400 and "not in" in err["error"]
    assert ctx.workspace["cghs"] == {}


def test_phase3_railway_no_cghs_candidates_or_confirmation(client, ctx):
    body = _upload_body(generic_layout_pdf(), scheme="railway")
    status, rv = client.post("/api/extract/review", body)
    assert status == 200
    assert rv["status"] == "pending_catalogue"
    assert rv["cghs_catalogue_count"] == 0
    assert all(i["cghs"]["suggested_code"] is None for i in rv["items"])
    status, err = client.post("/api/extraction/confirm", {
        **body, "confirmed": True, "source_sha256": rv["source_sha256"],
        "selections": _selections(rv)})
    assert status == 400 and "Railway rate catalogue pending" in err["error"]


# --- 6. Unreadable / invalid PDFs & OCR honesty -----------------------------

def test_phase3_invalid_pdf_rejected(client):
    for raw in (b"not a pdf", invalid_pdf()):
        status, err = client.post("/api/extract/review", _upload_body(raw))
        assert status in (400, 500) and err.get("error")


def test_phase3_scanned_image_pdf_reports_no_ocr(client):
    status, rv = client.post("/api/extract/review",
                             _upload_body(scanned_image_only_pdf(),
                                          "synthetic_scanned.pdf"))
    assert status == 200
    assert rv["summary"]["item_count"] == 0
    assert rv["summary"]["missing_patient_fields"] == len(PATIENT_FIELDS)
    assert rv["confirmed"] is False
    assert "review" in rv["status"] or "catalogue" in rv["status"]
