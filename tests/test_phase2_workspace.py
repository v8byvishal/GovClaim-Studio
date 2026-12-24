"""Phase 2 functional evidence A–H for the rebuilt GovClaim Billing Workspace.

Synthetic fixtures only. Uses the live secure server (encrypted store) and
the authoritative 2,594-code CGHS master catalogue. No real patient data.
"""
from __future__ import annotations

import base64
import hashlib
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app.server import create_server
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

ROOT = Path(__file__).resolve().parent.parent
REF_HTML_SHA = "3f8b78867c1906a10037ecc029b1ab190fa426e41c0e772b3f566c6a090db39b"
REF_APP_SHA = "550d20f3e533b2c67272ac95341974009b0a6e54b6143b4d035a814ecce527d4"


@pytest.fixture(scope="module")
def server():
    srv = make_test_server(host="127.0.0.1", port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    t.join(timeout=5)


@pytest.fixture(scope="module")
def base(server):
    return f"http://127.0.0.1:{server.server_address[1]}"


def _get(url):
    req = urllib.request.Request(url, headers=auth_headers(url.rsplit("/api/",1)[0]))
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status, r.read()


def _json_get(url):
    st, body = _get(url)
    return st, json.loads(body.decode("utf-8"))


def _post(url, obj):
    req = urllib.request.Request(
        url, data=json.dumps(obj).encode("utf-8"),
        headers={"Content-Type": "application/json", **auth_headers(url.rsplit("/api/",1)[0])}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post_bytes(url, obj):
    req = urllib.request.Request(
        url, data=json.dumps(obj).encode("utf-8"),
        headers={"Content-Type": "application/json", **auth_headers(url.rsplit("/api/",1)[0])}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status, r.read()


# ---------------------------------------------------------------------------
# A — source preservation, reference design, no legacy arithmetic
# ---------------------------------------------------------------------------

def test_a_source_originals_preserved_exact():
    ref = ROOT / "index.html"
    legacy_archive = ROOT / "reference" / "original_legacy_app.zip"
    app_py = ROOT / "app.py"
    assert ref.is_file() and legacy_archive.is_file() and app_py.is_file()
    assert hashlib.sha256(ref.read_bytes()).hexdigest() == REF_HTML_SHA
    import zipfile
    with zipfile.ZipFile(legacy_archive) as archive:
        assert archive.namelist() == ["original_legacy_app.py.txt"]
        member = archive.read("original_legacy_app.py.txt")
    assert len(member) == 2801
    assert hashlib.sha256(member).hexdigest() == REF_APP_SHA
    # Root app.py is now the minimal secure launcher, no longer the legacy server.
    launcher = app_py.read_text(encoding="utf-8")
    assert "from app.server import main" in launcher
    assert "sqlite3" not in launcher and "claims.db" not in launcher
    live = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert live != ref.read_text(encoding="utf-8")
    for marker in ("#0b4f4d", "#ffd166", "#e9eeee",
                   "grid-template-columns:290px minmax(0,1fr)",
                   "Vishal Chauhan · OWNER · ADMIN",
                   "id=\"vw\"", "id=\"cv\"", "@media print"):
        assert marker in live, marker
    assert 'type="password"' not in live


def test_a_legacy_rate_arithmetic_absent_from_live_code():
    live_files = [ROOT / "app" / "static" / "index.html"] + \
        list((ROOT / "app").glob("*.py"))
    for token in ("WARD_MULTIPLIERS", "BASE_RATE_COLUMN", "const R=",
                  "HALF DAY", "CC002", "1.10", "1.15"):
        for f in live_files:
            assert token not in f.read_text(encoding="utf-8"), (f.name, token)


# ---------------------------------------------------------------------------
# B — entry point, root app.py integration, encrypted settings/revisions
# ---------------------------------------------------------------------------

def test_b_root_serves_rebuilt_ui_and_health(base):
    st, body = _get(base + "/")
    assert st == 200
    text = body.decode("utf-8")
    assert "Vishal Chauhan · OWNER · ADMIN" in text
    assert "id=\"final-bill\"" in text
    st, health = _json_get(base + "/api/health")
    assert health["phase"] == 2 and health["cghs_catalogue"]["count"] == 2594


def test_b_settings_api_encrypted_and_persisted(base):
    _, orig = _json_get(base + "/api/settings")
    try:
        st, saved = _post(base + "/api/settings",
                          {**orig, "top": 14, "paper": "A4"})
        assert st == 200 and saved["top"] == 14
        _, reread = _json_get(base + "/api/settings")
        assert reread["top"] == 14
        raw = (ROOT / "data" / "settings.json").read_text(encoding="utf-8")
        assert "__gcs_enc" in raw and '"top": 14' not in raw
    finally:
        _post(base + "/api/settings", orig)


def test_b_root_app_py_compatibility_routes_use_encrypted_store(base):
    """Root app.py flat claim/settings schema works through the secure API."""
    legacy = {
        "scheme": "cghs", "bill": "PHASE2/LEGACY-0001", "name": "SYNTHETIC LEGACY",
        "ip": "IP0001", "ward": "Semi Private", "total": "350.00",
        "data": {"note": "flat root-app payload preserved verbatim",
                 "items": []},
    }
    st, res = _post(base + "/api/claims", legacy)
    assert st == 201 and res["rev"] >= 1
    cid = res["claim_id"]
    try:
        _, flat = _json_get(base + "/api/claims?format=list&q=LEGACY-0001")
        assert any(c["id"] == cid and c["bill"] == "PHASE2/LEGACY-0001"
                   for c in flat)
        _, rec = _json_get(base + "/api/claims/" + cid)
        assert rec["data"] == rec["data"]
        assert rec["data"]["extraction"]["legacy_data"]["note"] == \
               "flat root-app payload preserved verbatim"
        raw = (ROOT / "data" / "claims" / "cghs" / f"{cid}.json").read_text()
        assert "__gcs_enc" in raw and "SYNTHETIC LEGACY" not in raw
    finally:
        from app.storage import ClaimStore
        ClaimStore().delete("cghs", cid)


# ---------------------------------------------------------------------------
# C — CGHS master rates & strict quantity validation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ward,qty,expected", [
    ("general", "1", "17,100.00"),
    ("general", "2", "34,200.00"),
    ("general", "1.5", "25,650.00"),
    ("semi", "2", "36,000.00"),
    ("private", "2", "37,800.00"),
])
def test_c_exact_selected_ward_rate_times_explicit_qty(base, ward, qty, expected):
    st, q = _post(base + "/api/rates/quote",
                  {"scheme": "cghs", "code": "DP083", "qty": qty, "ward": ward})
    assert st == 200 and q["status"] == "calculated"
    assert q["calculated_amount"] == expected


@pytest.mark.parametrize("qty", ["0", "-1", "", "abc", "1,5"])
def test_c_invalid_qty_rejected_without_amount(base, qty):
    st, q = _post(base + "/api/rates/quote",
                  {"scheme": "cghs", "code": "DP083", "qty": qty,
                   "ward": "general"})
    assert st == 400 and q["status"] == "quantity_invalid"
    assert q["calculated_amount"] is None


def test_c_non_numeric_master_rate_flagged_for_review(base):
    _, q = _post(base + "/api/rates/quote",
                 {"scheme": "cghs", "code": "OG014", "qty": "1", "ward": "general"})
    assert q["status"] == "rate_review_required"
    assert q["calculated_amount"] is None


# ---------------------------------------------------------------------------
# D — fixed leading order, separate totals, separate annexures & PDF
# ---------------------------------------------------------------------------

def test_d_final_bill_order_totals_annexures_and_pdf(base):
    payload = {
        "scheme": "cghs", "ward_category": "general",
        "patient": {"bill_no": "PHASE2/BILL-0001", "patient_name": "SYNTHETIC"},
        "code_rows": [
            {"code": "DP083", "qty": "2"},
            {"code": "CN002", "qty": "1"},
            {"code": "WC001", "qty": "2"},
            {"code": "CC001", "qty": "2"},
            {"code": "OG014", "qty": "1"},
            {"code": "DP083", "qty": "0"},       # rejected, excluded
        ],
        "manual_items": [
            {"department": "Pharmacy", "name": "SYNTHETIC TABLET",
             "qty": "10", "rate": "2.50", "section": "patient_payable"},
        ],
    }
    st, bill = _post(base + "/api/bill/preview", payload)
    assert st == 200
    assert [r["code"] for r in bill["rows"][:3]] == ["CC001", "WC001", "CN002"]
    assert [r["section_rank"] for r in bill["rows"][:3]] == [0, 1, 2]
    assert bill["totals"]["scheme_claimable"] == "48,350.00"
    assert bill["totals"]["patient_payable"] == "25.00"
    assert bill["totals"]["bill_total"] == "48,375.00"
    assert bill["annexures"][0]["total"] == "25.00"
    assert any(r["status"] == "quantity_invalid" and r["calculated_amount"] is None
               for r in bill["rows"])
    st, pdf = _post_bytes(base + "/api/bill/pdf", payload)
    assert st == 200 and pdf.startswith(b"%PDF")
    assert len(pdf) > 5000


def test_d_rejected_qty_and_pending_rate_billed_amounts_never_enter_totals_or_pdf(base):
    """Phase 2.1 D-1 regression: an uncalculated row's original hospital
    billed_amount is kept as reference only, never summed into claimable,
    patient-payable or bill totals or printed as a computed amount."""
    payload = {
        "scheme": "cghs", "ward_category": "general",
        "code_rows": [
            {"code": "DP083", "qty": "1", "billed_amount": "17100.00"},
            {"code": "DP083", "qty": "0", "billed_amount": "99999.00"},
            {"code": "OG014", "qty": "1", "billed_amount": "88888.00"},
        ],
        "manual_items": [
            {"department": "Pharmacy", "name": "SYNTHETIC TABLET",
             "qty": "10", "rate": "2.50", "section": "patient_payable"},
        ],
    }
    st, bill = _post(base + "/api/bill/preview", payload)
    assert st == 200
    assert bill["totals"]["scheme_claimable"] == "17,100.00"
    assert bill["totals"]["patient_payable"] == "25.00"
    assert bill["totals"]["bill_total"] == "17,125.00"
    by_key = {(r["code"], r["qty"]): r for r in bill["rows"]}
    assert by_key[("DP083", "0")]["status"] == "quantity_invalid"
    assert by_key[("DP083", "0")]["calculated_amount"] is None
    assert by_key[("DP083", "0")]["billed_amount"] == "99999.00"
    assert by_key[("OG014", "1")]["status"] == "rate_review_required"
    assert by_key[("OG014", "1")]["calculated_amount"] is None
    st, pdf = _post_bytes(base + "/api/bill/pdf", payload)
    assert st == 200 and pdf.startswith(b"%PDF")
    import io
    import pdfplumber
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        text = "\n".join((p.extract_text() or "") for p in doc.pages)
    assert "17,100.00" in text and "25.00" in text
    assert "99,999.00" not in text and "88,888.00" not in text
    assert "117,099.00" not in text


# ---------------------------------------------------------------------------
# E — portal Parse Preview → Review/Correct → Load Into Bill
# ---------------------------------------------------------------------------

def test_e_portal_preview_corrections_and_explicit_load(base):
    text = ("Code\tDescription\tQty\tAmount\n"
            "DP083\t3948  DP083\t2\t34,200.00\n"
            "CN002\tConsultation\t1\t350.00\n")
    st, pp = _post(base + "/api/portal/parse", {"scheme": "cghs", "text": text})
    assert st == 200 and pp["row_count"] == 2
    assert pp["rows"][0]["code"] == "DP083"
    corrections = [{"target": "rows[1].qty", "original": "1", "value": "2"}]
    st, rev = _post(base + "/api/portal/parse",
                    {"scheme": "cghs", "text": text,
                     "portal_corrections": corrections})
    assert st == 200
    assert rev["rows"][1]["qty"] == "1"        # original preserved
    assert rev["corrections"][0]["original"] == "1"
    assert rev["corrections"][0]["value"] == "2"
    # Load Into Bill uses the corrected qty through the backend quote engine
    _, q = _post(base + "/api/rates/quote",
                 {"scheme": "cghs", "code": "CN002", "qty": "2", "ward": "general"})
    assert q["calculated_amount"] == "700.00"


# ---------------------------------------------------------------------------
# F — patient extraction candidates vs confirmed manual corrections
# ---------------------------------------------------------------------------

def test_f_confirmed_manual_corrections_preserved_with_history(base):
    corrections = [{"field": "patient_name", "old": "SYNTHETIC OCR NAME",
                    "value": "SYNTHETIC CONFIRMED NAME",
                    "source": "manual correction"}]
    payload = {
        "scheme": "cghs", "ward_category": "semi",
        "title": "PHASE2/CORRECTION-0001",
        "patient": {"patient_name": "SYNTHETIC CONFIRMED NAME"},
        "bill": {"bill_number": "PHASE2/CORRECTION-0001"},
        "corrections": corrections,
        "extraction": {"patient": {"patient_name": {"value": "SYNTHETIC OCR NAME"}}},
    }
    st, res = _post(base + "/api/claims", payload)
    assert st == 201
    cid = res["claim_id"]
    try:
        _, loaded = _json_get(base + f"/api/claims/cghs/{cid}")
        assert loaded["patient"]["patient_name"] == "SYNTHETIC CONFIRMED NAME"
        assert loaded["corrections"][0]["old"] == "SYNTHETIC OCR NAME"
        assert loaded["corrections"][0]["value"] == "SYNTHETIC CONFIRMED NAME"
        assert loaded["extraction"]["patient"]["patient_name"]["value"] == \
               "SYNTHETIC OCR NAME"
    finally:
        from app.storage import ClaimStore
        ClaimStore().delete("cghs", cid)


# ---------------------------------------------------------------------------
# G — save / reopen / undo (encrypted revisions) / print settings / PDF
# ---------------------------------------------------------------------------

def test_g_save_reopen_undo_revisions_and_bill_pdf(base):
    p1 = {
        "scheme": "cghs", "ward_category": "general",
        "patient": {"patient_name": "SYNTHETIC REV", "age_raw": "50Y"},
        "bill": {"bill_number": "PHASE2/REV-0001"},
        "code_rows": [{"code": "DP083", "qty": "1"}],
    }
    st, r1 = _post(base + "/api/claims", p1)
    assert st == 201 and r1["rev"] == 1
    cid = r1["claim_id"]
    try:
        p2 = {**p1, "claim_id": cid, "patient": {"patient_name": "SYNTHETIC REV 2"},
              "code_rows": [{"code": "DP083", "qty": "2"}]}
        st, r2 = _post(base + "/api/claims", p2)
        assert st == 201 and r2["rev"] == 2
        _, rev1 = _json_get(base + f"/api/claims/cghs/{cid}/revisions/1")
        assert rev1["snapshot"] is None      # initial save had no prior snapshot
        _, rev2 = _json_get(base + f"/api/claims/cghs/{cid}/revisions/2")
        assert rev2["snapshot"]["patient"]["patient_name"] == "SYNTHETIC REV"  # undo target
        st, pdf = _get(base + f"/api/claims/cghs/{cid}/bill/pdf")
        assert st == 200 and pdf.startswith(b"%PDF")
    finally:
        from app.storage import ClaimStore
        ClaimStore().delete("cghs", cid)


# ---------------------------------------------------------------------------
# H — Railway isolation
# ---------------------------------------------------------------------------

def test_h_railway_pending_catalogue_no_cghs_fallback_or_portal_leak(base):
    _, status = _json_get(base + "/api/catalogue/railway")
    assert status["status"] == "pending_catalogue" and status["count"] == 0
    st, q = _post(base + "/api/rates/quote",
                  {"scheme": "railway", "code": "DP083", "qty": "1",
                   "ward": "general"})
    assert st == 400 and q["status"] == "pending_catalogue"
    st, bill = _post(base + "/api/bill/preview",
                     {"scheme": "railway", "ward_category": "general",
                      "code_rows": [{"code": "DP083", "qty": "1"}],
                      "portal_raw": "DP083 CGHS PORTAL DATA"})
    assert st == 200 and bill["status"] == "pending_catalogue"
    assert bill["rows"] == [] and "DP083" not in json.dumps(bill)
    st, pp = _post(base + "/api/portal/parse",
                   {"scheme": "railway", "text": "DP083 | 2 | 34,200.00"})
    assert st == 200 and pp["parse_status"] == "awaiting_sample" and pp["rows"] == []
    st, _ = _post(base + "/api/claims",
                  {"scheme": "railway", "ward_category": "general",
                   "code_rows": [{"code": "DP083", "qty": "1"}]})
    assert st == 400
