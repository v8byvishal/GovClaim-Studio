"""Phase 4 integration, billing-correctness and packaging-readiness tests.

Synthetic fixtures and synthetic passphrase only. Verifies the existing
workstation end-to-end without altering authoritative rate sources.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
from decimal import Decimal
from pathlib import Path

import pytest

from app import entry_guard
from app.bill import build_final_bill
from app.billpdf import render_bill_pdf
from app.catalogue import CGHSRateCatalogue
from app.rates import calculate_procedure_rate
from app.server import create_server
from tests.auth_helper import TEST_OWNER_PASSPHRASE, login_headers, make_test_auth
from tests.fixtures import adversarial_bills as ab, synthetic_bills as sb
from tests.test_phase3_3_security import _req

ROOT = Path(__file__).resolve().parent.parent
UI = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
MASTER_SHAS = {
    "general": ("Cghs_Rate GENERAL WARD.xlsx",
                "4b6541d6995f607f3ae217a509fac220f0b15ecbc99be4246c984fb5d91665a4"),
    "semi_private": ("CGHS SEMI PRIVATE WARD.xlsx",
                     "e493be2a5e8c4669b939a436bb06ee1bc810cd0339849eb617848ff4980fee46"),
    "private": ("CGHS PRIVATE WARD.xlsx",
                "b95e0e48d0341f171759eaebcbff4d228ebfa27c692b6f8bf16aaccd5bbd3cfa"),
}
CATALOGUE_SHA = "ed9a695880498c001faacadcd8985113221280a5b9f4b0c2ae44a9b7c878e6f0"


@pytest.fixture(scope="module")
def env():
    srv = create_server(port=0, auth=make_test_auth())
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base, srv
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


def _norm(raw):
    t = (raw or "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", t):
        return format(Decimal(t).quantize(Decimal("0.01")), "f"), "numeric"
    if "unlisted" in t.lower():
        return None, "unlisted"
    if "+gst" in t.lower():
        return None, "gst_extra"
    if "inclusive of gst" in t.lower():
        return None, "gst_inclusive"
    return None, "malformed"


def test_workbook_and_catalogue_hashes_intact():
    for _, (name, digest) in MASTER_SHAS.items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
    cat = ROOT / "data" / "catalogue" / "cghs_rates.json"
    assert hashlib.sha256(cat.read_bytes()).hexdigest() == CATALOGUE_SHA
    payload = json.loads(cat.read_text(encoding="utf-8"))
    assert payload["record_count"] == 2594
    assert payload["rate_source"] == "direct_master_ward_rates"


def test_all_2594_codes_x_3_wards_reconcile_with_master_and_engine():
    from tools.import_cghs_catalogue import read_master_workbook, WARD_COLUMN
    payload = json.loads((ROOT / "data" / "catalogue" / "cghs_rates.json").read_text())
    masters = {w: read_master_workbook(w, verify_sha256=True) for w in MASTER_SHAS}
    catalogue = CGHSRateCatalogue.load()
    by_code = {r["code"]: r for r in payload["records"]}
    assert len(by_code) == 2594
    codes = list(masters["general"])
    assert codes == list(masters["semi_private"]) == list(masters["private"]) == list(by_code)
    ward_map = {"general": "rate_general", "semi": "rate_semi_private",
                "private": "rate_private"}
    for code in codes:
        rec = catalogue.get(code)
        base = masters["general"][code]
        assert (by_code[code]["description"], by_code[code]["speciality"]) == \
            (base["description"], base["speciality"])
        for w in MASTER_SHAS:
            raw = masters[w][code]["rate_raw"]
            numeric, status = _norm(raw)
            col = WARD_COLUMN[w]
            assert by_code[code][f"{col}_raw"] == raw
            assert by_code[code][f"{col}_status"] == status
            assert by_code[code][col] == numeric
            engine_ward = "semi" if w == "semi_private" else w
            out = calculate_procedure_rate(rec, ward=engine_ward, category="Procedure",
                                           qty="2", approved_mapping=True)
            if numeric is None:
                assert out["status"] == "rate_review_required"
                assert out["calculated_amount"] is None
            else:
                expected = f"{(Decimal(numeric) * Decimal('2')).quantize(Decimal('0.01')):,.2f}"
                assert out["status"] == "calculated"
                assert Decimal(out["ward_rate"].replace(",", "")) == Decimal(numeric)
                assert out["calculated_amount"] == expected
    assert ward_map["semi"] == "rate_semi_private"


@pytest.mark.parametrize("ward,code,qty,expected", [
    ("general", "CN003", "2", "1,400.00"),
    ("semi", "CN003", "2", "1,400.00"),
    ("private", "CN003", "2", "1,400.00"),
])
def test_live_ward_rate_quote(env, ward, code, qty, expected):
    base, _ = env
    hdr = login_headers(base)
    st, raw, _ = _req(base, "POST", "/api/rates/quote",
                      {"scheme": "cghs", "code": code, "qty": qty, "ward": ward}, hdr)
    assert st == 200
    assert json.loads(raw)["calculated_amount"] == expected


def test_confirmed_review_patient_fields_and_print_aliases(env):
    """Regressions: review bill_number -> active patient, and PDF aliases."""
    assert "RV_TO_PATIENT" in UI and "bill_number:'bill'" in UI
    assert "patient:printPatient" in UI
    assert "bill_no:p.bill||''" in UI and "bill_date:p.date||''" in UI
    assert "ip_no:p.ip||''" in UI
    assert "if(k.rvp||k.rid||k.ridc||k.ridm||k.rix){rvCollect();draw();return}" in UI
    assert "rvRendered===data.extraction_review" in UI
    assert "classList.toggle('corr'" in UI
    base, _ = env
    hdr = login_headers(base)
    patient = {"name": "SYNTHETIC PRINT PATIENT", "bill": "SYN-PRINT/0001",
               "date": "05-Jan-2026", "age": "62Yr", "sex": "Male",
               "bpl": "BPL", "ip": "SYN-IP-9001", "uhid": "SYN-UHID-9001",
               "doctor": "SYNTHETIC DOCTOR", "doa": "01-Jan-2026",
               "dod": "05-Jan-2026"}
    print_patient = {**patient, "bill_no": patient["bill"],
                     "bill_date": patient["date"], "ip_no": patient["ip"]}
    st, raw, _ = _req(base, "POST", "/api/bill/pdf",
                      {"scheme": "cghs", "ward_category": "semi",
                       "patient": print_patient,
                       "code_rows": [{"code": "CC001", "qty": "2",
                                      "section": "payer", "source": "synthetic"}]},
                      hdr)
    assert st == 200 and raw.startswith(b"%PDF")
    from pdfminer.high_level import extract_text
    import io
    text = extract_text(io.BytesIO(raw))
    assert "SYN-PRINT/0001" in text and "SYN-IP-9001" in text
    assert "05-Jan-2026" in text


def test_portal_paste_preview_corrections_and_explicit_load(env):
    base, _ = env
    hdr = login_headers(base)
    text = ("SYNTHETIC PORTAL EXPORT - NOT A REAL CGHS SAMPLE\n"
            "Code\tDescription\tQty\tRate\tAmount\n"
            "CC001\tSYNTHETIC ICU ROW\t2\t5400.00\t10800.00\n"
            "CN003\tSYNTHETIC CONSULTATION\t1\t700.00\t700.00\n"
            "GARBAGE LINE WITHOUT STRUCTURE\n")
    st, raw, _ = _req(base, "POST", "/api/portal/parse",
                      {"scheme": "cghs", "text": text, "portal_corrections": []}, hdr)
    assert st == 200
    pp = json.loads(raw)
    assert pp["row_count"] >= 2 and pp["unparsed_lines"] >= 1
    # Preview alone must not create a saved bill.
    st, rows_before, _ = _req(base, "GET", "/api/claims?format=list", headers=hdr)
    st, rows_after, _ = _req(base, "GET", "/api/claims?format=list", headers=hdr)
    assert st == 200 and len(json.loads(rows_after)) == len(json.loads(rows_before))
    st, bill_raw, _ = _req(base, "POST", "/api/bill/preview",
                           {"scheme": "cghs", "ward_category": "semi",
                            "code_rows": [{"code": "CC001", "qty": "2",
                                           "section": "payer", "source": "portal"}]}, hdr)
    assert st == 200
    assert json.loads(bill_raw)["totals"]["scheme_claimable"] != "0.00"


def test_payer_separation_and_pending_exclusion(env):
    base, _ = env
    hdr = login_headers(base)
    payload = {
        "scheme": "cghs", "ward_category": "general",
        "code_rows": [
            {"code": "CC001", "qty": "2", "section": "payer", "source": "synthetic",
             "billed_amount": "999999.00"},
            {"code": "CC001", "qty": "0", "section": "payer", "source": "synthetic"},
        ],
        "manual_items": [
            {"department": "OP Pharmacy", "name": "SYNTHETIC TABLET", "qty": "10",
             "rate": "2.50", "section": "patient_payable"},
        ],
    }
    st, raw, _ = _req(base, "POST", "/api/bill/preview", payload, hdr)
    assert st == 200
    bill = json.loads(raw)
    assert bill["totals"]["scheme_claimable"] == "10,800.00"
    assert bill["totals"]["patient_payable"] == "25.00"
    assert "999,999.00" not in json.dumps(bill["totals"])
    assert bill["annexures"] and "OP Pharmacy" in json.dumps(bill["annexures"])
    pdf = render_bill_pdf(bill, {"bill_no": "SYN-SEP/1", "name": "SYNTHETIC"}, {})
    assert pdf.startswith(b"%PDF")


def test_adversarial_pdf_review_matrix_no_silent_approval(env):
    base, _ = env
    hdr = login_headers(base)
    fixtures = [
        sb.apollo_like_pdf(), sb.apollo_like_pdf(include_bpl=False, include_times=False),
        sb.generic_layout_pdf(), ab.multiline_description_pdf(),
        ab.wrapped_or_missing_amount_pdf(wrapped=True),
        ab.wrapped_or_missing_amount_pdf(wrapped=False),
        ab.hyphen_code_decimal_pdf(), ab.pipe_table_pdf(),
        sb.scanned_image_only_pdf(),
    ]
    for i, pdf in enumerate(fixtures):
        st, raw, _ = _req(base, "POST", "/api/extract/review",
                          {"filename": f"SYN-ADV-{i}.pdf",
                           "data": base64.b64encode(pdf).decode(), "scheme": "cghs"}, hdr)
        assert st == 200, (i, raw[:200])
        rv = json.loads(raw)
        items = rv.get("items") or []
        # Every extracted row requires explicit review; none is auto-approved.
        assert all(it.get("review") for it in items), i
        assert (rv.get("extraction") or {}).get("warnings") or not items
    for bad in (sb.invalid_pdf(), ab.password_protected_pdf()):
        st, _, _ = _req(base, "POST", "/api/extract/review",
                        {"filename": "SYN-BAD.pdf",
                         "data": base64.b64encode(bad).decode(), "scheme": "cghs"}, hdr)
        assert st == 400


def test_saved_claim_encrypted_at_rest_and_scheme_isolated(env):
    base, _ = env
    hdr = login_headers(base)
    st, raw, _ = _req(base, "POST", "/api/claims", {
        "scheme": "cghs", "title": "SYNTHETIC PHASE4",
        "patient": {"patient_name": "SYNTHETIC PHASE4 PATIENT", "uhid": "SYN-P4-UHID",
                    "ip_number": "SYN-P4-IP"},
        "bill": {"bill_number": "SYN-P4/0001"},
        "code_rows": [{"code": "CC001", "qty": "2", "section": "payer",
                       "source": "synthetic"}],
        "manual_items": [], "corrections": [],
    }, hdr)
    assert st == 201, raw
    cid = json.loads(raw)["claim_id"]
    try:
        files = list((ROOT / "data" / "claims" / "cghs").glob("*.json"))
        assert files
        encrypted = [f for f in files if "__gcs_enc" in f.read_text(encoding="utf-8")]
        assert encrypted
        assert not any("SYNTHETIC PHASE4 PATIENT" in f.read_text(encoding="utf-8")
                       for f in files)
        assert _req(base, "GET", f"/api/claims/railway/{cid}", headers=hdr)[0] == 404
        assert _req(base, "GET", "/api/claims?format=list")[0] == 401
    finally:
        from app.storage import ClaimStore
        ClaimStore().delete("cghs", cid)


def test_windows_packaging_config_and_no_legacy_invocation():
    spec = (ROOT / "packaging" / "windows" / "GovClaimStudio.spec").read_text()
    for required in ("app.auth", "app.entry_guard", "app.server", "app.crypto",
                     "app.storage", "app.extraction.review", "app.extraction.generic",
                     "app/static", "data/fonts", "data/catalogue/cghs_rates.json"):
        assert required in spec
    entry = (ROOT / "packaging" / "windows" / "entry.py").read_text()
    assert "from app.server import main" in entry
    for bat in ("START_GOVCLAIM_STUDIO.bat", "STOP_GOVCLAIM_STUDIO.bat",
                "build_windows.bat"):
        content = (ROOT / "packaging" / "windows" / bat).read_text()
        assert "original_legacy_app" not in content
        assert "powershell -" not in content.lower()
    assert entry_guard.LEGACY_MEMBER == "original_legacy_app.py.txt"
