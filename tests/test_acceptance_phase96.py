"""Phase 9.6 acceptance suite — the 17 acceptance checks from the spec.

Each test names the acceptance item it verifies. Focused suites cover the
same areas in depth; this file is the acceptance-level gate. Synthetic
fixtures only; no real patient data; Apollo real-source regressions are
reported as skipped (their inputs are absent), never as passed.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

from app.extraction.config import default_config
from app.extraction.format_detect import (HospitalDocInfo, detect_hospital,
                                          layout_signature)
from app.extraction.schema import (PRIMARY_FIELDS, extract_primary_fields,
                                   scan_primary_lines)

ROOT = pathlib.Path(__file__).resolve().parents[1]

EXPECTED_11 = [
    "patient_name", "age", "sex", "bill_number", "bpl", "ip_number",
    "uhid", "doctor", "doa", "dod", "bill_date",
]
FORBIDDEN = ("address", "phone", "mobile", "attendant", "relation",
             "guardian", "contact")


class _Page:
    def __init__(self, lines=()):
        self._lines = list(lines)
        self.height = 842.0
    def extract_text(self):
        return "\n".join(self._lines)
    def extract_words(self, extra_attrs=None):
        return []


# -- 1 -------------------------------------------------------------------
def test_a01_schema_is_exactly_the_eleven_primary_fields():
    assert list(PRIMARY_FIELDS) == EXPECTED_11
    assert len(PRIMARY_FIELDS) == 11


# -- 2 -------------------------------------------------------------------
def test_a02_no_address_phone_attendant_fields():
    for f in PRIMARY_FIELDS:
        assert not any(b in f for b in FORBIDDEN), f
    # and the standard bill's Section A mirrors the schema exactly
    from app.standard_bill import build_standard_bill
    from app.models import RailwayClaim
    claim = RailwayClaim.from_dict({"scheme": "railway", "patient": {}})
    bill = build_standard_bill(claim.to_dict())
    keys = [r["key"] for r in bill["section_a"]]
    assert keys == EXPECTED_11


# -- 3 -------------------------------------------------------------------
def test_a03_doa_dod_distinct_bill_date_independent():
    lines = [
        "Date of Admission : 05-12-2026 09:15",
        "Date of Discharge : 08-12-2026 18:40",
        "Bill Date : 09-12-2026",
    ]
    got = scan_primary_lines(lines, page=1)
    assert got["doa"].value == "2026-12-05 09:15"
    assert got["dod"].value == "2026-12-08 18:40"
    assert got["doa"].value != got["dod"].value
    assert got["bill_date"].value == "2026-12-09"
    # bill date stays blank when not printed even though DOD exists
    got2 = scan_primary_lines(
        ["Date of Discharge : 08-12-2026 18:40"], page=1)
    assert got2["dod"].value == "2026-12-08 18:40"
    bd = got2.get("bill_date")
    assert bd is None or not bd.value


# -- 4 -------------------------------------------------------------------
def test_a04_ip_uhid_distinct_and_collision_flagged():
    got = scan_primary_lines(
        ["IP No : IP-771   UHID : SR55441"], page=1)
    assert got["ip_number"].value == "IP-771"
    assert got["uhid"].value == "SR55441"
    assert got["ip_number"].value != got["uhid"].value
    # identical IP and UHID is suspicious -> both flagged for review
    from app.extraction.models import ExtractedValue
    ev = ExtractedValue(value="SAME123", raw="SAME123", page=1)
    recs = extract_primary_fields(
        _Page(), header_patient={"ip_number": ev, "uhid": ev},
        header_bill={})
    assert recs["ip_number"].value == "SAME123"
    assert recs["uhid"].value == "SAME123"
    assert recs["ip_number"].review is True
    assert recs["uhid"].review is True
    assert "same value" in recs["ip_number"].note


# -- 5 -------------------------------------------------------------------
def test_a05_blanks_never_fabricated():
    got = scan_primary_lines(["Some unrelated line with no labels"],
                             page=1)
    for key in EXPECTED_11:
        rec = got.get(key)
        if rec is None:
            continue
        assert not rec.value, key
    recs = extract_primary_fields(_Page(), header_patient={},
                                  header_bill={})
    assert list(recs) == EXPECTED_11            # all 11 present, none lost
    for key in EXPECTED_11:
        assert not recs[key].value, key         # None/"" — never invented
        assert recs[key].review is True         # blanks need human eyes


# -- 6 -------------------------------------------------------------------
def test_a06_standard_bill_sections_a_to_e_and_honesty():
    from app.models import RailwayClaim
    from app.standard_bill import (STANDARD_BILL_LABEL,
                                   STANDARD_BILL_NOTICE, build_standard_bill)
    claim = RailwayClaim.from_dict({
        "scheme": "railway",
        "patient": {"patient_name": "SYNTHETIC ACCEPTANCE PATIENT"},
        "bill": {"bill_number": "SYN-ACC-1"},
    })
    bill = build_standard_bill(claim.to_dict())
    assert bill["label"] == STANDARD_BILL_LABEL
    assert bill["official_format"] is False
    assert STANDARD_BILL_NOTICE.strip()
    assert [r["key"] for r in bill["section_a"]] == EXPECTED_11
    for sec in ("section_b", "section_c", "section_d", "section_e"):
        assert sec in bill
    # hospital/document info (Section B) never mixes into Section A
    bkeys = set(bill["section_b"])
    assert "patient_name" not in bkeys


# -- 7 -------------------------------------------------------------------
def test_a07_reconciliation_independent_never_adjusted():
    from app.models import RailwayClaim
    from app.standard_bill import build_standard_bill
    claim = RailwayClaim.from_dict({
        "scheme": "railway",
        "line_items": [
            {"scheme": "railway", "department": "D (111111)",
             "section": "payer", "sl_no": "1", "service_code": "1",
             "description_raw": "ITEM 1", "qty_raw": "1",
             "unit_rate_raw": "10.00", "amount_raw": "10.00",
             "amount": "10.00", "source_page": 1},
        ],
        "finance": {"exact_department_sum": "99.99", "discrepancies": []},
    })
    bill = build_standard_bill(claim.to_dict())
    sec = bill["section_d"]
    assert sec["computed_lines_total"] == "10.00"
    assert sec["printed"]["department_total_printed"] == "99.99"
    # difference recorded, both originals untouched
    assert any(d["code"] == "lines_vs_printed_department_total"
               for d in sec["discrepancies"])
    assert "never adjusted" in sec["note"]


# -- 8 -------------------------------------------------------------------
def test_a08_correction_requires_reason_and_is_reversible():
    from app.models import RailwayClaim
    from app.standard_bill import primary_fields_for_claim
    base = {"scheme": "railway",
            "patient": {"patient_name": "ORIGINAL NAME"}}
    claim = RailwayClaim.from_dict(base).to_dict()
    claim["corrections"] = [{
        "kind": "patient_field", "field": "patient_name",
        "original": "ORIGINAL NAME", "value": "FIXED NAME",
        "reason": "dictation error", "user": "tester",
        "at": "2026-12-01T10:00:00Z", "evidence": {}, "reversed": False,
    }]
    eff = primary_fields_for_claim(claim)
    assert eff["patient_name"]["value"] == "FIXED NAME"
    assert eff["patient_name"]["corrected"] is True
    # reversing restores the original effective value
    claim["corrections"][0]["reversed"] = True
    eff2 = primary_fields_for_claim(claim)
    assert eff2["patient_name"]["value"] == "ORIGINAL NAME"
    assert eff2["patient_name"]["corrected"] is False
    # history entry still present for audit
    assert claim["corrections"][0]["reason"] == "dictation error"


# -- 9 -------------------------------------------------------------------
def test_a09_originals_never_overwritten_by_correction():
    from app.models import RailwayClaim
    from app.standard_bill import primary_fields_for_claim
    claim = RailwayClaim.from_dict({
        "scheme": "railway",
        "patient": {"patient_name": "ORIGINAL NAME"},
        "extraction": {"primary": {
            "patient_name": {"value": "ORIGINAL NAME",
                             "raw": "Name : ORIGINAL NAME", "page": 1}}},
    }).to_dict()
    claim["corrections"] = [{
        "kind": "patient_field", "field": "patient_name",
        "original": "ORIGINAL NAME", "value": "FIXED NAME",
        "reason": "r", "user": "t", "at": "t", "evidence": {},
        "reversed": False,
    }]
    eff = primary_fields_for_claim(claim)
    assert eff["patient_name"]["value"] == "FIXED NAME"
    assert eff["patient_name"]["original_value"] == "ORIGINAL NAME"
    # extraction snapshot untouched
    assert claim["extraction"]["primary"]["patient_name"]["value"] == \
        "ORIGINAL NAME"
    # claim's own saved patient value untouched
    assert claim["patient"]["patient_name"] == "ORIGINAL NAME"


# -- 10 ------------------------------------------------------------------
def test_a10_profile_pending_not_reusable_until_approved(tmp_path,
                                                         monkeypatch):
    from app.extraction.profiles import (approve_profile, match_profile,
                                         propose_profile)
    monkeypatch.setenv("GOVCLAIM_HOSPITAL_PROFILES_PATH",
                       str(tmp_path / "p.json"))
    sig = layout_signature(["patient_name", "bpl"], "Acceptance Hospital")
    rec = propose_profile("Acceptance Hospital", sig)
    assert rec["status"] == "pending"
    assert match_profile(sig) is None           # not reusable yet
    approve_profile(rec["id"])
    assert match_profile(sig) is not None       # only after approval


# -- 11 ------------------------------------------------------------------
def test_a11_hospital_identity_from_layout_only():
    # HospitalDocInfo carries no patient-info source by construction
    info = detect_hospital([_Page(["Name : Apollo Named Patient"])],
                           filename="scan.pdf")
    assert isinstance(info, HospitalDocInfo)
    assert info["source"] == "document_layout_only"
    assert "patient" not in (info.get("method") or "")
    # layout signature ignores patient values entirely: same labels +
    # hospital -> same signature no matter the patient-facing content
    a = layout_signature(["patient_name", "uhid"], "City Care Hospital")
    b = layout_signature(["patient_name", "uhid"], "city-care-hospital")
    assert a == b


# -- 12 ------------------------------------------------------------------
def test_a12_offline_ocr_only_no_cloud_ever():
    from app.extraction import ocr as ocr_mod
    status = ocr_mod.engine_status()
    assert "no cloud OCR" in status["reason"]
    blob = json.dumps(status).lower()
    for token in ("http://", "https://", "google", "azure", "aws", "api_"):
        assert token not in blob
    # typed config exposes no network endpoints either
    cfg = default_config()
    fields = {f for dc in (cfg.ocr,) for f in dc.__dataclass_fields__}
    assert not any("url" in f or "endpoint" in f or "key" in f
                   for f in fields), fields


# -- 13 ------------------------------------------------------------------
def test_a13_railway_never_stores_portal_paste():
    import urllib.request
    from app.server import create_server
    srv = create_server(port=0)
    import threading
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        req = urllib.request.Request(
            base + "/api/claims",
            data=json.dumps({
                "scheme": "railway",
                "title": "acceptance portal isolation",
                "patient": {"patient_name": "SYNTHETIC PATIENT"},
                "portal_raw": "SHOULD NEVER BE STORED",
            }).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            saved = json.loads(resp.read().decode())
        with urllib.request.urlopen(
                base + f"/api/claims/railway/{saved['claim_id']}",
                timeout=30) as resp:
            claim = json.loads(resp.read().decode())
        assert claim["portal_paste"] is None
        # and the standard bill carries no portal content either
        with urllib.request.urlopen(
                base + f"/api/claims/railway/{saved['claim_id']}"
                       "/standard-bill", timeout=30) as resp:
            bill = json.loads(resp.read().decode())
        assert "SHOULD NEVER BE STORED" not in json.dumps(bill)
        assert "portal" not in json.dumps(bill).lower()
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)


# -- 14 ------------------------------------------------------------------
def test_a14_scheme_isolation_cross_access_blocked():
    import urllib.error
    import urllib.request
    from app.server import create_server
    srv = create_server(port=0)
    import threading
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def post(path, payload):
            req = urllib.request.Request(
                base + path, data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return resp.status, json.loads(resp.read().decode())
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode())

        def get(path):
            try:
                with urllib.request.urlopen(base + path, timeout=30) as r:
                    return r.status, json.loads(r.read().decode())
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode())

        st, cghs = post("/api/claims", {
            "scheme": "cghs", "title": "isolation",
            "patient": {"patient_name": "SYNTHETIC CGHS PATIENT"}})
        assert st in (200, 201)
        cid = cghs["claim_id"]
        # a CGHS claim is not reachable under the railway scheme
        st, body = get(f"/api/claims/railway/{cid}/standard-bill")
        assert st == 404, body
        # scheme field on the document class is fixed per subclass
        from app.models import CGHSClaim, RailwayClaim
        assert RailwayClaim.from_dict(
            {"scheme": "cghs"}).scheme == "railway"
        assert CGHSClaim.from_dict(
            {"scheme": "railway"}).scheme == "cghs"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)


# -- 15 ------------------------------------------------------------------
def test_a15_security_posture_preserved():
    import urllib.request
    from app.server import create_server
    srv = create_server(port=0)
    import threading
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # localhost bind only
        assert srv.server_address[0] in ("127.0.0.1", "::1")
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        with urllib.request.urlopen(base + "/api/admin/status",
                                    timeout=30) as resp:
            status = json.loads(resp.read().decode())
        assert status.get("default_pin") is None   # no default/admin PIN
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)


# -- 16 ------------------------------------------------------------------
def test_a16_standard_bill_pdf_renders_with_page_numbers():
    from app.models import RailwayClaim
    from app.pdfgen import build_standard_bill_pdf
    from app.standard_bill import build_standard_bill
    claim = RailwayClaim.from_dict({
        "scheme": "railway",
        "patient": {"patient_name": "SYNTHETIC PDF PATIENT",
                    "age_raw": "40", "sex": "F"},
        "bill": {"bill_number": "SYN-PDF-1"},
    })
    bill = build_standard_bill(claim.to_dict())
    data, pages = build_standard_bill_pdf(bill)
    assert data.startswith(b"%PDF") and pages >= 1
    # two-pass footer: "Page X of Y" present in the rendered words
    import pdfplumber
    import io
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        words = [w["text"] for w in pdf.pages[0].extract_words(
            extra_attrs=["fontname"])]
    joined = " ".join(words)
    assert "Page" in joined and "of" in joined


# -- 17 ------------------------------------------------------------------
def test_a17_apollo_real_sources_absent_reported_as_skipped():
    """Five Apollo real-bill regressions exist in tests/private and must
    report as SKIPPED (inputs absent) — never as passed."""
    private = ROOT / "tests" / "private" / "test_extraction_private.py"
    assert private.exists()
    py = str(ROOT / ".venv" / "bin" / "python")
    if not pathlib.Path(py).exists():  # pragma: no cover
        py = sys.executable
    proc = subprocess.run(
        [py, "-m", "pytest", str(private), "-q", "--no-header",
         "-p", "no:cacheprovider"],
        capture_output=True, text=True, cwd=str(ROOT), timeout=300)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out          # skips are a clean exit
    summary = [ln for ln in out.splitlines() if " skipped" in ln
               or " passed" in ln or " failed" in ln]
    joined = "\n".join(summary)
    assert "failed" not in joined
    assert " passed" not in joined            # nothing passed without inputs
    assert "skipped" in joined
