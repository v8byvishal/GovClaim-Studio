"""Phase 3.1 — adversarial hospital PDF extraction acceptance audit.

All fixtures are clearly labelled SYNTHETIC test documents generated in memory
(``tests/fixtures/``). No real patient data, no OCR claim, no universal PDF
compatibility claim. Each test maps to a reproduced Phase 3.1 defect or an
independent adversarial requirement.
"""
from __future__ import annotations

import base64
import http.client
import http.server
import io
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app.extraction import extract_bill
from app.extraction.review import PATIENT_FIELDS, build_review, confirm_review
from app.extraction.sections import LEADING_ORDER, classify_section
from app.rates import calculate_procedure_rate, _rates_of
from app.server import AppContext, make_handler
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

from fixtures.adversarial_bills import (
    header_pdf,
    hyphen_code_decimal_pdf,
    multiline_description_pdf,
    password_protected_pdf,
    pipe_table_pdf,
    wrapped_or_missing_amount_pdf,
)
from fixtures.synthetic_bills import (
    generic_layout_pdf,
    invalid_pdf,
    scanned_image_only_pdf,
)


@pytest.fixture(scope="module")
def ctx():
    return make_test_context()


class Client:
    def __init__(self, context):
        self.server = http.server.HTTPServer(("127.0.0.1", 0),
                                             make_handler(context))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def post(self, route, body):
        req = urllib.request.Request(
            self.base + route, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", **auth_headers(self.base)})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def post_raw(self, route, raw_bytes):
        conn = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_address[1], timeout=15)
        conn.request("POST", route, body=raw_bytes,
                     headers={"Content-Type": "application/json", **auth_headers(self.base)})
        r = conn.getresponse()
        out = r.status, r.read()[:300]
        conn.close()
        return out

    def get(self, route):
        with urllib.request.urlopen(urllib.request.Request(self.base + route, headers=auth_headers(self.base)), timeout=20) as r:
            return r.status, r.read().decode("utf-8")

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def client(ctx):
    c = Client(ctx)
    yield c
    c.close()


def _body(pdf: bytes, filename="synthetic.pdf", scheme="cghs") -> dict:
    return {"filename": filename, "data": base64.b64encode(pdf).decode("ascii"),
            "scheme": scheme}


# --- A. Patient-field challenge (D-1, D-2, D-3, D-4) ------------------------

def test_d1_ip_no_uhid_same_line_no_cross_field_copy():
    pdf = header_pdf([
        "Name : SYNTHETIC SAME LINE", "Age : 50Y   Sex : Male",
        "UHID : SYN-U-004   IP No : SYN-IP-004",
        "Bill No : SYN-BILL-004", "Doctor Name : Dr. Same Line"])
    rv = build_review(extract_bill(io.BytesIO(pdf), "cghs", "synthetic.pdf"),
                      AppContext().cghs_catalogue, "cghs")
    pf = rv["patient_fields"]
    assert pf["uhid"]["value"] == "SYN-U-004"
    assert pf["uhid"]["raw"] == "SYN-U-004"
    assert pf["ip_number"]["value"] == "SYN-IP-004"
    assert pf["ip_number"]["raw"] == "SYN-IP-004"
    assert pf["ip_number"]["page"] == 1 and pf["uhid"]["page"] == 1


def test_d2_header_label_variants_no_value_absorption():
    pdf = header_pdf([
        "Name : SYNTHETIC VARIANTS", "Age : 45Y", "Sex : Male",
        "Bill Number : SYN-BN-009", "IPD No : SYN-IPD-009",
        "Doctor : Dr. Variants", "BPL Status : BPL"])
    rv = build_review(extract_bill(io.BytesIO(pdf), "cghs", "synthetic.pdf"),
                      AppContext().cghs_catalogue, "cghs")
    pf = rv["patient_fields"]
    for key, expected in (("sex", "Male"), ("bill_number", "SYN-BN-009"),
                          ("ip_number", "SYN-IPD-009"),
                          ("doctor", "Dr. Variants"), ("bpl_status", "BPL")):
        assert pf[key]["value"] == expected, key
        assert pf[key]["raw"] == expected and pf[key]["page"] == 1


@pytest.mark.parametrize("lines,key,expected", [
    (["Name : SYNTHETIC INITIALS", "Name :   K.  R.   SHARMA   JR"], "patient_name", "K. R. SHARMA JR"),
    (["Name : SYNTHETIC ORDER", "Sex : Female   Age : 38Y"], "age", "38Y"),
    (["Name : SYNTHETIC ORDER", "Sex : Female   Age : 38Y"], "sex", "Female"),
    (["Name : SYNTHETIC DATES", "Admission Date : 2026/01/05 14:20",
      "Discharge Date : 06-Jan-2026", "Date : 06-Jan-2026 Time : 15:00"], "doa", "2026/01/05"),
    (["Name : SYNTHETIC DATES", "Admission Date : 2026/01/05 14:20"], "admission_time", "14:20"),
    (["Name : SYNTHETIC TIMEONLY", "Admission Date : 10:30 AM"], "admission_time", "10:30 AM"),
    (["Name : SYNTHETIC TIMEONLY", "Admission Date : 10:30 AM"], "doa", None),
])
def test_a_patient_field_edge_cases(lines, key, expected):
    rv = build_review(extract_bill(io.BytesIO(header_pdf(lines)), "cghs", "synthetic.pdf"),
                      AppContext().cghs_catalogue, "cghs")
    assert rv["patient_fields"][key]["value"] == expected


def test_d3_ambiguous_bpl_and_d4_multiple_doctors_flagged():
    rv = build_review(extract_bill(io.BytesIO(header_pdf([
        "Name : SYNTHETIC AMBIGUOUS", "Billing Type : CGHS / Cash",
        "Doctor Name : Dr. One / Dr. Two"])), "cghs", "synthetic.pdf"),
        AppContext().cghs_catalogue, "cghs")
    assert rv["patient_fields"]["bpl_status"]["review"] is True
    assert rv["patient_fields"]["doctor"]["review"] is True


def test_a_missing_fields_never_invented_and_all_evidence_has_page():
    rv = build_review(extract_bill(io.BytesIO(header_pdf([
        "Name : SYNTHETIC ONLY NAME", "Bill No : SYN-ONLY-001"])),
        "cghs", "synthetic.pdf"), AppContext().cghs_catalogue, "cghs")
    assert set(rv["patient_fields"]) == {k for k, _, _ in PATIENT_FIELDS}
    assert rv["patient_fields"]["age"]["value"] is None
    assert rv["patient_fields"]["sex"]["value"] is None
    assert rv["patient_fields"]["doctor"]["value"] is None
    for f in rv["patient_fields"].values():
        if f["value"] is not None:
            assert f["raw"] and f["page"] == 1


# --- B. Item-table challenge (D-5, D-6, D-7) --------------------------------

def test_d5_multiline_description_first_line_preserved():
    rv = build_review(extract_bill(io.BytesIO(multiline_description_pdf()),
                                   "cghs", "synthetic.pdf"),
                      AppContext().cghs_catalogue, "cghs")
    assert len(rv["items"]) == 2
    first = rv["items"][0]
    assert first["description"].startswith("Per Day Ward charges including nursing care")
    assert "linen for general ward accommodation" in first["description"]
    assert first["hospital_code"] == "WC001"
    assert first["qty"] == "2" and first["hospital_amount"] == "3000.00"
    assert first["raw_text"].count("\n") == 1


@pytest.mark.parametrize("wrapped,expected_amt", [(True, "700.00"), (False, None)])
def test_d6_wrapped_and_missing_amount_flagged_not_fabricated(wrapped, expected_amt):
    pdf = wrapped_or_missing_amount_pdf(wrapped=wrapped)
    rv = build_review(extract_bill(io.BytesIO(pdf), "cghs", "synthetic.pdf"),
                      AppContext().cghs_catalogue, "cghs")
    assert len(rv["items"]) == 1
    it = rv["items"][0]
    assert it["hospital_amount"] == expected_amt
    assert it["review"] is True
    codes = [w["code"] for w in rv["extraction"]["warnings"]]
    assert ("generic_missing_amount" in codes) == (not wrapped)


def test_d7_hyphenated_code_blank_code_and_decimal_qty():
    rv = build_review(extract_bill(io.BytesIO(hyphen_code_decimal_pdf()),
                                   "cghs", "synthetic.pdf"),
                      AppContext().cghs_catalogue, "cghs")
    assert len(rv["items"]) == 2
    assert rv["items"][0]["hospital_code"] == "SYN-TAB"
    assert rv["items"][0]["description"] == "Synthetic Tablet"
    assert rv["items"][1]["hospital_code"] == ""
    assert rv["items"][1]["qty"] == "0.5"
    assert rv["items"][1]["hospital_amount"] == "50.13"


def test_b_decimal_amounts_and_numbers_in_description_not_confused():
    from fixtures.synthetic_bills import apollo_like_pdf
    rv = build_review(extract_bill(io.BytesIO(apollo_like_pdf(multiline=True)),
                                   "cghs", "synthetic.pdf"),
                      AppContext().cghs_catalogue, "cghs")
    assert all(i["qty"] in ("1", "2", "10") for i in rv["items"])
    assert all(i["hospital_amount"] in ("10800.00", "350.00", "25.00", "90.00")
               for i in rv["items"])


# --- C. Multi-page / layout challenge (D-8) ----------------------------------

def test_d8_unparseable_layout_reports_warnings_not_silent_skip():
    rv = build_review(extract_bill(io.BytesIO(pipe_table_pdf()),
                                   "cghs", "synthetic.pdf"),
                      AppContext().cghs_catalogue, "cghs")
    assert rv["summary"]["page_count"] == 2
    assert rv["summary"]["item_count"] == 0
    codes = [w["code"] for w in rv["extraction"]["warnings"]]
    assert "generic_unparsed_line" in codes
    assert "generic_layout_no_items" in codes
    assert "1 | ICU Bed Charges" not in str(rv["items"])


def test_c_corrupted_and_password_protected_pdfs_rejected(client):
    for raw in (invalid_pdf(), password_protected_pdf()):
        st, out = client.post("/api/extract/review", _body(raw))
        assert st == 400 and out.get("error")


def test_c_scanned_image_only_pdf_no_ocr_claimed(client):
    st, rv = client.post("/api/extract/review", _body(scanned_image_only_pdf()))
    assert st == 200
    assert rv["summary"]["item_count"] == 0
    assert rv["summary"]["missing_patient_fields"] == len(PATIENT_FIELDS)
    assert rv["confirmed"] is False


# --- D. Section-classification challenge (D-9, D-10) -------------------------

@pytest.mark.parametrize("dept,desc,expected,review", [
    ("ICU", "Paracetamol 500mg Tablet", "Pharmacy", True),
    ("ICU", "Disposable Syringe 5ml", "Consumables", True),
    ("ICU", "Urine Routine Examination", "Investigations", True),
    ("ICU", "ICU/CCU/PICU/MICU/HDU (For all categories of ward entitlement, inclusive of Room Rent)", "ICU / HDU", False),
    ("Ward", "Paracetamol 500mg Tablet", "Pharmacy", True),
    ("Ward", "Disposable Gloves pair", "Consumables", True),
    ("Ward Charges", "Room Rent per day", "Ward Charges", False),
    ("Room Rent", "ICU Room Rent per day", "Other Hospital Charges", True),
    ("Room Rent", "ICU Room Rent", "Other Hospital Charges", True),
    ("HDU", "High Dependency Unit Charges", "ICU / HDU", False),
    ("Cath Lab", "Coronary Angiography", "Cathlab / OT", False),
    ("Consultation", "Consultation for Inpatients", "Consultation Charges", False),
    ("General Surgery", "Paracetamol 500mg Tablet", "Pharmacy", True),
])
def test_d_section_classification_adversarial(dept, desc, expected, review):
    cls = classify_section(dept, desc)
    assert cls["section"] == expected
    assert cls["review"] is review


def test_d9_icu_iol_consumable_not_accommodation():
    cls = classify_section("ICU", "Hydrophobic Foldable IOL Multi Piece")
    assert cls["section"] == "Consumables" and cls["review"] is True


def test_d10_icu_pharmacy_description_not_accommodation():
    cls = classify_section("ICU", "ICU Pharmacy Charges")
    assert cls["section"] == "Pharmacy" and cls["review"] is True


def test_d_leading_order_and_source_order_preserved(client):
    _, rv = client.post("/api/extract/review", _body(generic_layout_pdf()))
    by_id = {i["id"]: i for i in rv["items"]}
    ordered = [by_id[i] for i in rv["ordered_item_ids"]]
    assert LEADING_ORDER == ("ICU / HDU", "Ward Charges", "Consultation Charges")
    assert [x["government_section"] for x in ordered] == [
        "Ward Charges", "Consultation Charges", "Consumables", "Pharmacy"]
    assert [(x["dept_index"], x["item_index"]) for x in ordered] == sorted(
        (x["dept_index"], x["item_index"]) for x in ordered)


# --- E. CGHS matching challenge ---------------------------------------------

@pytest.mark.parametrize("desc,code,status,conf", [
    ("", "WC001", "matched", "high"),                                  # exact code
    ("Per Day Ward charges", "", "matched", "high"),                   # exact description
    ("Per Day Ward charge", "", "candidate", "low"),                   # spelling variation
    ("Consultation for Outpatients", "", "candidate", "low"),          # clinically different
    ("Paracetamol 500mg Tablet", "", "unmatched", "none"),             # different strength
    ("Paracetamol 650mg Syrup", "", "unmatched", "none"),              # different formulation
    ("USG guided intervention - specialized procedures excluding cost of catheter or biopsy gun", "",
     "conflict", "review"),                                            # similar names, diff codes
    ("SYNTHETIC NONEXISTENT PROCEDURE XYZ", "", "unmatched", "none"),  # no match
    ("Cost of Intravascular ultrasound (IVUS) Catheter excluding GST", "CP023", "matched", "high"),
    ("SYNTHETIC UNLISTED ITEM", "UNLISTED", "unmatched", "none"),
    ("Exploration of abdominal Haematoma (after laparotomy/ LSCS)", "OG014", "matched", "high"),
])
def test_e_cghs_candidates_never_auto_approved(ctx, desc, code, status, conf):
    from app.rates import _build_index, match_item
    idx = _build_index(ctx.cghs_catalogue)
    m = match_item({"description_raw": desc, "item_name": "", "service_code": code},
                   ctx.cghs_catalogue, index=idx)
    assert m["status"] == status and m["confidence"] == conf
    assert m["chosen_code"] is None


def test_e_selected_ward_rate_direct_from_master_and_non_numeric_blocked(ctx):
    rec = ctx.cghs_catalogue.get("WC001")
    assert _rates_of(rec) == {"rate_general": "1500.00",
                              "rate_semi_private": "3000.00",
                              "rate_private": "4500.00"}
    for ward, rate, amt in (("general", "1,500.00", "3,000.00"),
                            ("semi", "3,000.00", "6,000.00"),
                            ("private", "4,500.00", "9,000.00")):
        q = calculate_procedure_rate(rec, ward=ward, category="Procedure",
                                     qty="2", approved_mapping=True)
        assert (q["status"], q["ward_rate"], q["calculated_amount"]) == (
            "calculated", rate, amt)
    for code in ("OG014", "IMOP05"):
        q = calculate_procedure_rate(ctx.cghs_catalogue.get(code), ward="general",
                                     category="Procedure", qty="1",
                                     approved_mapping=True)
        assert q["status"] == "rate_review_required"
        assert q["calculated_amount"] is None


# --- F. Critical review-to-load integrity (D-11, D-12) -----------------------

def test_f_full_review_to_load_integrity(client, ctx):
    ctx.workspace = {"cghs": {}, "railway": {}}
    raw = generic_layout_pdf()
    body = _body(raw, "synthetic_generic.pdf")
    st, rv = client.post("/api/extract/review", body)
    assert st == 200 and len(rv["items"]) == 4
    assert all(i["uncertain_marked"] is False for i in rv["items"])
    by = {i["id"]: i for i in rv["items"]}
    sels = [{
        "id": it["id"], "qty": it["qty"] or "", "description": it["description"],
        "approved_code": it["cghs"]["suggested_code"], "removed": False,
        "uncertain_marked": False, "approved": True,
    } for it in rv["items"]]
    # 3 patient name, 4 description, 5 code, 6 qty
    sels[0]["description"] = "CORRECTED Ward charges description"
    sels[0]["corrections"] = [{
        "field": "item:d2i0.description", "original": by["d2i0"]["description"],
        "value": sels[0]["description"]}]
    sels[0]["approved_code"] = "CN002"
    sels[0]["qty"] = "3"
    # 7 remove one row
    sels[1]["removed"] = True
    # 8 mark another row uncertain (Pharmacy annexure, no approval)
    sels[3]["uncertain_marked"] = True
    sels[3]["approved"] = False
    sels[3]["approved_code"] = None
    payload = {**body, "confirmed": True, "ward_category": "general",
               "source_sha256": rv["source_sha256"], "selections": sels,
               "patient_corrections": [{
                   "field": "patient_name",
                   "original": "SYNTHETIC GENERIC PATIENT",
                   "value": "CORRECTED PATIENT NAME"}]}
    st, out = client.post("/api/extraction/confirm", payload)
    assert st == 200, out
    assert [r["code"] for r in out["code_rows"]] == ["CN002"]
    assert out["code_rows"][0]["qty"] == "3"
    assert out["code_rows"][0]["original_description"] == by["d2i0"]["description"]
    assert out["code_rows"][0]["mapping_history"][0]["approved_code"] == "CN002"
    assert [m["department"] for m in out["manual_items"]] == ["Consumables"]
    assert any(u["id"] == "d5i0" and "uncertain" in u["reason"]
               for u in out["unmapped_items"])
    assert not any("d3i0" in str(x) for x in out["unmapped_items"])
    row = out["bill"]["rows"][0]
    assert row["ward_rate"] == "350.00"      # general master rate for CN002
    assert row["calculated_amount"] == "1,050.00"
    assert row["billed_amount"] == "3,000.00"  # original hospital amount kept separate
    assert out["bill"]["totals"] == {
        "scheme_claimable": "1,050.00", "patient_payable": "500.00",
        "unclassified_pending": "0.00", "bill_total": "1,550.00"}
    assert out["corrected_patient_fields"]["patient_name"] == "CORRECTED PATIENT NAME"
    hist = out["corrections"]
    assert any(c["field"] == "patient_name" and c["original"] == "SYNTHETIC GENERIC PATIENT"
               and c["value"] == "CORRECTED PATIENT NAME" and c["source_page"] == 1
               and c["at"] and "revision" in c for c in hist)
    assert any(c["field"] == "item:d2i0.description" and c["original"] == by["d2i0"]["description"]
               and c["value"] == "CORRECTED Ward charges description" and c["source_page"] == 2
               for c in hist)
    assert ctx.workspace["cghs"]["code_rows"] == out["code_rows"]
    # Repeated confirmation must not duplicate rows
    st2, out2 = client.post("/api/extraction/confirm", payload)
    assert st2 == 200 and len(ctx.workspace["cghs"]["code_rows"]) == 1
    # Modified PDF → SHA-256 rejection
    modified = generic_layout_pdf(patient="MODIFIED SYNTHETIC PATIENT")
    st3, out3 = client.post("/api/extraction/confirm",
                            {**payload, "data": base64.b64encode(modified).decode()})
    assert st3 == 400 and "SHA-256" in out3["error"]
    assert len(ctx.workspace["cghs"]["code_rows"]) == 1


def test_d11_uncertain_annexure_requires_explicit_approval(ctx):
    rv = build_review(extract_bill(io.BytesIO(generic_layout_pdf()), "cghs",
                                   "synthetic.pdf"), ctx.cghs_catalogue, "cghs")
    sels = [{"id": it["id"], "qty": it["qty"] or "",
             "approved_code": it["cghs"]["suggested_code"],
             "uncertain_marked": it["id"] == "d5i0", "approved": False}
            for it in rv["items"]]
    out = confirm_review(rv, sels, scheme="cghs", ward="semi",
                         catalogue=ctx.cghs_catalogue, confirmed=True)
    assert [m["department"] for m in out["annexure_lines"]] == ["Consumables"]
    assert any(u["id"] == "d5i0" for u in out["unmapped_items"])
    assert out["bill"]["totals"]["patient_payable"] == "500.00"


def test_d12_missing_sha256_rejected(client, ctx):
    ctx.workspace = {"cghs": {}, "railway": {}}
    body = _body(generic_layout_pdf())
    st, err = client.post("/api/extraction/confirm",
                          {**body, "confirmed": True, "selections": []})
    assert st == 400 and "source_sha256" in err["error"]
    assert ctx.workspace["cghs"] == {}


# --- G. Persistence & security ----------------------------------------------

def test_g_oversized_uploads_base64_pdf_and_isolation(client, ctx):
    ctx.workspace = {"cghs": {}, "railway": {}}
    st, out = client.post("/api/extract/review", {
        "filename": "x.pdf", "data": "A" * 7_100_000, "scheme": "cghs"})
    assert st == 400 and "oversized" in out["error"]
    st, out = client.post_raw("/api/extract/review",
                              json.dumps({"filename": "x.pdf",
                                          "data": "A" * 7_100_000,
                                          "scheme": "cghs"}).encode())
    assert st == 400 and b"oversized" in out
    assert client.post("/api/extract/review", {
        "filename": "x.pdf", "data": "!!bad!!", "scheme": "cghs"})[0] == 400
    assert client.post("/api/extract/review", _body(invalid_pdf()))[0] == 400
    _, rv = client.post("/api/extract/review", _body(generic_layout_pdf()))
    assert client.post("/api/extraction/confirm", {
        **_body(generic_layout_pdf()), "confirmed": True,
        "source_sha256": rv["source_sha256"],
        "selections": [{"id": "bogus", "qty": "1", "approved_code": "WC001"}]})[0] == 400
    # Railway cannot use CGHS extraction workflow
    _, rail = client.post("/api/extract/review",
                          _body(generic_layout_pdf(), scheme="railway"))
    assert rail["cghs_catalogue_count"] == 0
    assert all(i["cghs"]["suggested_code"] is None for i in rail["items"])
    assert client.post("/api/extraction/confirm", {
        **_body(generic_layout_pdf(), scheme="railway"), "confirmed": True,
        "source_sha256": rail["source_sha256"], "selections": []})[0] == 400


def test_g_no_disk_writes_or_patient_leak_in_unrelated_endpoints(client, ctx):
    root = Path("/home/user/GovClaim-Studio")
    before = {str(p) for p in root.rglob("*") if ".git" not in p.parts}
    client.post("/api/extract/review", _body(generic_layout_pdf()))
    after = {str(p) for p in root.rglob("*") if ".git" not in p.parts}
    assert after == before
    for route in ("/api/health", "/api/catalogue/cghs", "/api/settings",
                  "/api/claims?format=list"):
        st, txt = client.get(route)
        assert st == 200
        assert "SYNTHETIC GENERIC PATIENT" not in txt
        assert "SYN-GEN-UHID" not in txt


# ---------------------------------------------------------------------------
# Phase 3.2 real-browser regression guards (D-15 .. D-20)
# ---------------------------------------------------------------------------

def test_phase32_pdfjs_is_vendored_locally():
    """D-15: offline/CDN-blocked browsers must still load the PDF viewer."""
    root = Path(__file__).resolve().parent.parent
    html = (root / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "cdnjs.cloudflare.com" not in html
    assert 'src="/static/vendor/pdfjs/pdf.min.js"' in html
    for name in ("pdf.min.js", "pdf.worker.min.js"):
        vendor = root / "app" / "static" / "vendor" / "pdfjs" / name
        assert vendor.is_file() and vendor.stat().st_size > 100_000


def test_phase32_review_layout_and_confirmation_script_contract():
    """D-16 .. D-19: responsive table, visible edits, manual code, no overlap."""
    html = (Path(__file__).resolve().parent.parent / "app" / "static"
            / "index.html").read_text(encoding="utf-8")
    assert ".rv .rvtable{width:100%;max-width:100%;overflow-x:auto" in html
    assert ".rv table{min-width:780px}" in html
    assert "body.rv-open main{margin-left:44%}" in html
    assert "if(k.rvp||k.rid||k.ridc||k.ridm||k.rix){rvCollect();draw();return}" in html
    assert 'data-ridm="${it.id}"' in html
    assert "manualKeep=(data.manual_items||[]).filter(m=>!m.source_id)" in html
    assert "const annex=(out.annexure_lines||out.manual_items||[])" in html


def test_phase32_print_pdf_has_no_internal_review_annotations():
    """D-20: generated Final Bill PDF carries no internal review annotations."""
    import io
    import pdfplumber
    from app.billpdf import render_bill_pdf
    payload = {
        "scheme": "cghs", "ward_category": "general",
        "patient": {"patient_name": "SYNTHETIC PRINT CHECK"},
        "code_rows": [{"code": "WC001", "qty": "2", "section": "payer",
                       "billed_amount": "3000.00", "source": "synthetic"}],
        "manual_items": [],
        "reconciliation": [],
        "corrections": [{"field": "item:x.description", "original": "OLD RAW",
                         "value": "NEW RAW", "kind": "item_field"}],
        "extraction_review": {"internal_review_highlight": "MUST NOT LEAK"},
    }
    raw = render_bill_pdf(payload, payload.get("patient"))
    assert raw.startswith(b"%PDF-")
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        text = "\n".join(p.extract_text() or "" for p in pdf.pages)
        assert sum(len(p.annots or []) for p in pdf.pages) == 0
    assert "MUST NOT LEAK" not in text and "OLD RAW" not in text
    assert "NEW RAW" not in text
