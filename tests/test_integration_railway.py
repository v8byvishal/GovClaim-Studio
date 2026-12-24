"""Phase 9 — Railway workflow E2E + cross-scheme isolation (both ways).

HONESTY NOTE — read before citing these results:
  Every Railway artefact in this module is clearly labelled SYNTHETIC
  (see tests/railway_fixture.py). No Railway bill, portal sample or rate
  list was ever supplied to this project (PROJECT_INPUT_AUDIT), so
  NOTHING here verifies against actual Railway hospital documents. The
  Railway production calculation stays disabled (no assumed base-rate
  column, pending/unconfirmed catalogue structure).

Sections covered: Railway workflow (upload → extract → portal paste →
duplicate review + undo → catalogue import/preview/conflict → save →
server restart → reopen → independent draft PDF) and cross-scheme
isolation in both directions (no cross reads, no cross writes, CGHS
rates/crosswalk never enter Railway, Railway catalogue never affects
CGHS matching).
"""
from __future__ import annotations

import base64
import io
import json
import os
import pathlib
import re
import threading
import urllib.error
import urllib.request

import pdfplumber
import pytest

from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server
from tests.railway_fixture import (BILL_NUMBER, PATIENT_NAME,
                                   SYNTHETIC_MARKERS,
                                   build_railway_fixture_pdf)

_dumps = json.dumps

RAILWAY_BANNER = "DRAFT \u2014 RAILWAY FORMAT NOT VERIFIED"
CGHS_BANNER = "DRAFT \u2014 PORTAL FORMAT NOT VERIFIED"


class _Resp:
    def __init__(self, status, body: bytes):
        self.status_code = status
        self._body = body

    def get_json(self):
        return json.loads(self._body.decode("utf-8")) if self._body else {}

    def get_data(self, as_text=False):
        return self._body.decode("utf-8") if as_text else self._body


class _Client:
    def __init__(self, base: str):
        self.base = base

    def _do(self, req, timeout=120):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return _Resp(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            return _Resp(exc.code, exc.read())

    def post(self, path, json=None):
        data = _dumps(json).encode("utf-8") if json is not None else b""
        req = urllib.request.Request(
            self.base + path, data=data,
            headers={"Content-Type": "application/json", **auth_headers(self.base)}, method="POST")
        return self._do(req)

    def get(self, path):
        return self._do(urllib.request.Request(self.base + path, method="GET", headers=auth_headers(self.base)))


def _start(ctx):
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, thread


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    """Server + isolated claims dir; restartable against the same dir."""
    # isolate the Railway catalogue on a temp path (Phase 7 pattern) so
    # imports in this module never touch data/catalogue/ in the workspace
    rw_path = tmp_path_factory.mktemp("rw-cat") / "railway_rates.json"
    os.environ["GOVCLAIM_RAILWAY_CATALOGUE_PATH"] = str(rw_path)
    ctx = make_test_context()
    claims_base = pathlib.Path(tmp_path_factory.mktemp("rw-claims"))
    ctx.store = ClaimStore(base_dir=claims_base)
    srv, thread = _start(ctx)

    class _Env:
        @staticmethod
        def restart():
            """Simulate an application restart: new context/server, same
            store directory and same catalogue files on disk."""
            ctx2 = make_test_context()
            ctx2.store = ClaimStore(base_dir=claims_base)
            srv2, th2 = _start(ctx2)
            return _Restarted(_Client(f"http://127.0.0.1:"
                                      f"{srv2.server_address[1]}"),
                              srv2, th2)

    class _Restarted:
        def __init__(self, client, srv, thread):
            self.client = client
            self._srv = srv
            self._thread = thread

        def close(self):
            self._srv.shutdown()
            self._srv.server_close()
            self._thread.join(timeout=5)

    # class-body attribute expressions cannot read enclosing function
    # locals — assign after the class statement instead.
    _Env.ctx = ctx
    _Env.store_base = claims_base
    _Env.client = _Client(f"http://127.0.0.1:{srv.server_address[1]}")

    yield _Env

    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)
    os.environ.pop("GOVCLAIM_RAILWAY_CATALOGUE_PATH", None)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def extract(env, scheme, pdf_bytes, filename="fixture.pdf"):
    r = env.client.post("/api/extract", {
        "scheme": scheme,
        "filename": filename,
        "data": base64.b64encode(pdf_bytes).decode("ascii"),
    })
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def save_claim(env, payload):
    r = env.client.post("/api/claims", json=payload)
    assert r.status_code in (200, 201), r.get_data(as_text=True)
    return r.get_json()["claim_id"]


def load_claim(env, cid, scheme="railway", client=None):
    c = client or env.client
    r = c.get(f"/api/claims/{scheme}/{cid}")
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def rw_dup_extraction():
    """Synthetic Railway extraction containing one exact duplicate pair
    (clearly synthetic rows — for the duplicate approve/undo flow)."""
    def item(sl):
        return {
            "department": "OP Pharmacy", "section": "payer", "sl_no": str(sl),
            "service_code": "900001", "description_raw": "",
            "item_name": "SYNTHETIC DUPLICATE ITEM",
            "hsn": "30049099", "pmis_reference": "700000001",
            "alias_parts": [], "doctor_raw": "", "start_date_raw": "",
            "end_date_raw": "", "qty_raw": "1.00", "unit": "TAB",
            "qty": "1.00", "unit_rate_raw": "10.00", "unit_rate": "10.00",
            "discount_pct_raw": "", "amount_raw": "10.00", "amount": "10.00",
            "raw_text": "", "source_page": 1, "confidence": "high",
            "review": "ok", "check": "no_check", "group_name": "",
        }
    return {
        "source": {"filename": "SYNTHETIC-RAILWAY-DUP.pdf",
                   "sha256": "c" * 64, "pages": 2, "scheme": "railway"},
        "patient": {}, "bill": {},
        "finance": {"fields": {}, "normalized": None},
        "totals": {"printed_service_amount": "20.00",
                   "printed_payer_total": "20.00",
                   "printed_patient_total": "0.00",
                   "printed_grand_total": "20.00",
                   "payer_section_sum": "20.00",
                   "patient_section_sum": "0.00",
                   "sections_sum": "20.00", "item_count": 2,
                   "department_records": 1, "department_count_page1": 1,
                   "page1_department_sum": "20.00"},
        "departments": [{
            "name": "OP Pharmacy", "section": "payer", "pages": [1],
            "printed_subtotals": [], "printed_dept_total": "20.00",
            "computed_total": "20.00", "items": [item(1), item(2)],
        }],
        "stats": {"department_count": 1, "item_count": 2},
        "warnings": [],
    }


def pdf_pages(doc):
    data = base64.b64decode(doc["pdf_base64"])
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return [p.extract_text() or "" for p in pdf.pages]


def norm(text: str) -> str:
    """Join hard-wrapped PDF lines so logical strings match."""
    return re.sub(r"[ \t]*\n[ \t]*", " ", text)


def has_words(text: str, phrase: str) -> bool:
    """All words of `phrase` appear in `text` in order.

    Table cells wrap across lines and pdfplumber interleaves the
    continuation with sibling columns on the same visual line, so a raw
    substring check would miss intact text (same helper as Phase 8).
    """
    pos = 0
    for tok in phrase.split():
        j = text.find(tok, pos)
        if j < 0:
            return False
        pos = j + len(tok)
    return True


# ---------------------------------------------------------------------------
# 1 — fixture labelling
# ---------------------------------------------------------------------------

def test_fixture_is_clearly_labelled_synthetic():
    """The Railway fixture itself must carry visible synthetic markers on
    its rendered pages — nobody can mistake it for a real document."""
    raw = build_railway_fixture_pdf()
    assert raw.startswith(b"%PDF")
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        assert len(pdf.pages) == 2
        p1 = pdf.pages[0].extract_text() or ""
        p2 = pdf.pages[1].extract_text() or ""
    assert SYNTHETIC_MARKERS[0] in p1          # page-1 footer marker
    assert SYNTHETIC_MARKERS[2] in p1          # synthetic patient name
    assert SYNTHETIC_MARKERS[1] in p2          # page-2 footer marker


# ---------------------------------------------------------------------------
# 2 — upload + extraction + financial summary (synthetic fixture)
# ---------------------------------------------------------------------------

def test_railway_upload_extraction_and_finance(env):
    ext = extract(env, "railway", build_railway_fixture_pdf())

    # header fields recovered from the synthetic bill
    assert ext["patient"]["patient_name"]["value"] == PATIENT_NAME
    assert ext["bill"]["bill_number"]["value"] == BILL_NUMBER
    assert ext["patient"]["uhid"]["value"] == "RW-SYN-0001"

    # both sections, dept totals computed == printed
    depts = {d["name"]: d for d in ext["departments"]}
    assert set(depts) == {"OP Pharmacy", "IP Pharmacy"}
    assert depts["OP Pharmacy"]["section"] == "payer"
    assert depts["IP Pharmacy"]["section"] == "patient_payable"
    assert depts["OP Pharmacy"]["printed_dept_total"] == "250.00"
    assert depts["OP Pharmacy"]["computed_total"] == "250.00"
    assert depts["IP Pharmacy"]["computed_total"] == "750.00"
    assert ext["stats"]["item_count"] == 3

    totals = ext["totals"]
    assert totals["printed_grand_total"] == "1,000.00"
    assert totals["payer_section_sum"] == "250.00"
    assert totals["patient_section_sum"] == "750.00"
    assert totals["sections_sum"] == "1,000.00"

    # page-2 financial summary, cash/non-cash/total all preserved
    norm = ext["finance"]["normalized"]
    assert norm is not None, ext["finance"]
    assert norm["deposit_cash"] == "500.00"
    assert norm["deposit_non_cash"] == "250.00"
    assert norm["deposit_total"] == "750.00"
    assert norm["to_pay_cash"] == "500.00"
    assert norm["to_pay_non_cash"] == "250.00"
    assert norm["to_pay_total"] == "750.00"
    # internally consistent fixture -> zero warnings, zero discrepancies
    assert ext["stats"]["warning_codes"] == [], ext["stats"]
    assert norm["discrepancies"] == [], norm["discrepancies"]


# ---------------------------------------------------------------------------
# 3 — portal paste: raw text preserved, CGHS parser never runs
# ---------------------------------------------------------------------------

def test_railway_portal_raw_text_preserved(env):
    raw = ("SYNTHETIC RAILWAY PORTAL PASTE - NOT A REAL PORTAL SAMPLE\n"
           f"{BILL_NUMBER} | 1,000.00 | SYNTHETIC ROW")
    ext = extract(env, "railway", build_railway_fixture_pdf())
    cid = save_claim(env, {
        "scheme": "railway", "title": "Phase 9 railway portal",
        "ward_category": "semi",
        "patient": {"patient_name": PATIENT_NAME},
        "bill": {"bill_number": BILL_NUMBER},
        "portal_raw": raw, "extraction": ext,
    })
    claim = load_claim(env, cid)
    paste = claim["portal_paste"]
    assert paste["scheme"] == "railway"
    assert paste["raw_text"] == raw                    # byte-exact
    assert paste["parse_status"] == "awaiting_sample"
    assert paste["mapping_status"] == "awaiting_sample"
    # the CGHS portal parser never ran on Railway text
    assert paste.get("fields") in (None, [])
    assert paste.get("rows") in (None, [])


# ---------------------------------------------------------------------------
# 3b — Railway store never receives CGHS rates or crosswalk imports
#      (runs BEFORE any catalogue import so the empty-catalogue guard
#      with its explicit CGHS message is the one exercised)
# ---------------------------------------------------------------------------

def test_railway_rejects_cghs_rate_mappings_and_crosswalk(env):
    ext = extract(env, "railway", build_railway_fixture_pdf())

    # CGHS-shaped rate mappings must fail loudly on Railway
    r = env.client.post("/api/claims", {
        "scheme": "railway", "title": "Phase 9 mapping guard",
        "patient": {"patient_name": PATIENT_NAME},
        "portal_raw": "", "extraction": ext,
        "rate_mappings": [{"service_code": "CN001350",
                           "catalogue_code": "CN001350",
                           "action": "approve"}],
    })
    assert r.status_code == 400, r.get_data(as_text=True)
    err = r.get_json()["error"]
    assert "CGHS" in err and "Railway" in err, err

    # crosswalk imports are CGHS-only
    r = env.client.post("/api/claims", {
        "scheme": "railway", "title": "Phase 9 crosswalk guard",
        "patient": {"patient_name": PATIENT_NAME},
        "portal_raw": "", "extraction": ext,
        "crosswalk_imports": [{"source": "cghs_crosswalk.csv"}],
    })
    assert r.status_code == 400, r.get_data(as_text=True)
    assert "CGHS-only" in r.get_json()["error"]


# ---------------------------------------------------------------------------
# 4 — Railway rate-list import: preview, conflicts, commit
# ---------------------------------------------------------------------------

def test_railway_catalogue_import_preview_conflicts_and_commit(env):
    clean = (
        "code,description,Speciality,Rate A,Rate B\n"
        "RW201,SYNTHETIC PHASE9 ONE,Surgery,100.00,110.00\n"
        "RW202,SYNTHETIC PHASE9 TWO,Medicine,50.00,55.00\n"
    )
    # preview only — nothing stored
    r = env.client.post("/api/catalogue/railway/import",
                        {"csv_text": clean, "source": "phase9.csv",
                         "commit": False})
    assert r.status_code == 200, r.get_data(as_text=True)
    pv = r.get_json()
    assert pv["commit"] is False
    s = pv["preview"]["summary"]
    assert (s["total"], s["ok"], s["invalid"], s["will_import"]) == (2, 2, 0, 2)
    assert s["duplicate"] == 0 and s["conflict"] == 0

    # commit -> imported, structure never assumed
    r = env.client.post("/api/catalogue/railway/import",
                        {"csv_text": clean, "source": "phase9.csv",
                         "commit": True})
    assert r.status_code == 200, r.get_data(as_text=True)
    res = r.get_json()
    assert res["applied"] == 2 and res["skipped"] == 0
    assert "ward_multiplier_applied" not in res["catalogue"]
    assert "base_rate_column" not in res["catalogue"]

    # re-import identical file -> duplicates reported, never doubled
    r = env.client.post("/api/catalogue/railway/import",
                        {"csv_text": clean, "source": "phase9.csv",
                         "commit": True})
    res2 = r.get_json()
    assert res2["preview"]["summary"]["duplicate"] == 2
    assert res2["applied"] == 0

    # conflicting row (same code, different content) -> reported + skipped
    conflict_csv = clean + "RW201,SYNTHETIC DIFFERENT CONTENT,Surgery,1.00,2.00\n"
    r = env.client.post("/api/catalogue/railway/import",
                        {"csv_text": conflict_csv, "source": "phase9b.csv",
                         "commit": False})
    pv3 = r.get_json()
    assert pv3["preview"]["summary"]["conflict"] == 1, pv3["preview"]["summary"]
    assert "never auto-resolved" in pv3["note"]
    r = env.client.post("/api/catalogue/railway/import",
                        {"csv_text": conflict_csv, "source": "phase9b.csv",
                         "commit": True})
    res3 = r.get_json()
    assert res3["preview"]["summary"]["conflict"] == 1
    assert res3["applied"] == 0, "conflicting rows must never be imported"


# ---------------------------------------------------------------------------
# 5 — duplicate review: approve then undo (Railway scheme)
# ---------------------------------------------------------------------------

def test_railway_duplicates_approve_then_undo(env):
    ext = rw_dup_extraction()
    r = env.client.post("/api/duplicates/analyze", json={"extraction": ext})
    assert r.status_code == 200, r.get_data(as_text=True)
    a = r.get_json()
    assert a["stats"]["groups_total"] == 1, a["stats"]
    g = a["groups"][0]

    cid = save_claim(env, {
        "scheme": "railway", "title": "Phase 9 railway dup",
        "patient": {"patient_name": PATIENT_NAME},
        "portal_raw": "", "extraction": ext,
    })

    # approve (acknowledge the synthetic missing-evidence flag loudly)
    r = env.client.post(f"/api/claims/railway/{cid}/duplicates",
                        {"action": "approve", "candidate_id": g["candidate_id"],
                         "acknowledge_missing": True})
    assert r.status_code == 200, r.get_data(as_text=True)
    d = r.get_json()["decisions"][0]
    assert d["status"] == "active", d
    assert d["decision"] == "approved", d

    # undo -> decision history keeps both entries, no active merge remains
    r = env.client.post(f"/api/claims/railway/{cid}/duplicates",
                        {"action": "undo", "candidate_id": g["candidate_id"]})
    assert r.status_code == 200, r.get_data(as_text=True)
    d = r.get_json()["decisions"][0]
    assert d["status"] == "undone", d
    assert [h["action"] for h in d["history"]] == ["approve", "undo"]

    # claim-level view: originals untouched by the undone merge
    claim = load_claim(env, cid)
    items = claim["extraction"]["departments"][0]["items"]
    assert len(items) == 2
    assert claim["duplicate_decisions"][0]["status"] == "undone"


# ---------------------------------------------------------------------------
# 6 — save → server restart → reopen (Railway claim intact)
# ---------------------------------------------------------------------------

def test_railway_save_server_restart_reopen(env):
    ext = extract(env, "railway", build_railway_fixture_pdf())
    corrections = [{"field": "ward_name",
                    "original": "SYNTHETIC WARD",
                    "value": "SYNTHETIC WARD - REVIEWED"}]
    raw = "SYNTHETIC RAILWAY PORTAL PASTE - NOT A REAL PORTAL SAMPLE"
    cid = save_claim(env, {
        "scheme": "railway", "title": "Phase 9 restart",
        "ward_category": "semi",
        "patient": {"patient_name": PATIENT_NAME},
        "bill": {"bill_number": BILL_NUMBER},
        "finance": {"deposit_total": "750.00", "to_pay_total": "750.00"},
        "portal_raw": raw, "extraction": ext, "corrections": corrections,
    })

    before = load_claim(env, cid)

    env2 = env.restart()
    try:
        after = load_claim(env, cid, client=env2.client)
    finally:
        env2.close()

    # portal / extraction / corrections / finance all intact after restart
    assert after["portal_paste"]["raw_text"] == raw
    assert after["corrections"] == before["corrections"]
    assert after["extraction"]["totals"] == before["extraction"]["totals"]
    assert after["extraction"]["stats"] == before["extraction"]["stats"]
    assert after["finance"] == before["finance"]
    assert after["patient"]["patient_name"] == PATIENT_NAME


# ---------------------------------------------------------------------------
# 7 — independent Railway draft PDF: no CGHS portal/rates/crosswalk data
# ---------------------------------------------------------------------------

def test_railway_draft_pdf_has_no_cghs_data(env):
    ext = extract(env, "railway", build_railway_fixture_pdf())
    cid = save_claim(env, {
        "scheme": "railway", "title": "Phase 9 railway pdf",
        "ward_category": "semi",
        "patient": {"patient_name": PATIENT_NAME},
        "bill": {"bill_number": BILL_NUMBER},
        "portal_raw": "SYNTHETIC RAILWAY PORTAL PASTE",
        "extraction": ext,
    })
    r = env.client.get(f"/api/claims/railway/{cid}/pdf/preview")
    assert r.status_code == 200, r.get_data(as_text=True)
    doc = r.get_json()
    assert doc["filename"] == f"railway_{cid}_claim_draft.pdf"
    pages = pdf_pages(doc)
    assert pages, "PDF has no pages"
    joined = norm("\n".join(pages))

    # Railway banner on EVERY page; CGHS banner never appears
    for i, text in enumerate(pages, start=1):
        assert RAILWAY_BANNER in text, f"page {i} missing Railway banner"
        assert CGHS_BANNER not in text, f"page {i} has CGHS banner"
    # no CGHS identifiers, crosswalk codes or CGHS rate catalogue content
    assert "CGHS" not in joined
    assert re.search(r"\bCN\d{5}\b", joined) is None
    # Railway data IS present (word-order check: kv-grid cells wrap)
    assert has_words(joined, PATIENT_NAME)
    assert has_words(joined, "SYNTHETIC PHARMACY ITEM")
    assert "1,000.00" in joined


# ---------------------------------------------------------------------------
# 8 — cross-scheme isolation: reads both directions
# ---------------------------------------------------------------------------

def test_cross_scheme_get_isolation_both_directions(env):
    cghs_ext = {
        "source": {"filename": "SYNTHETIC-CGHS.pdf", "sha256": "d" * 64,
                   "pages": 3, "scheme": "cghs"},
        "patient": {}, "bill": {},
        "finance": {"fields": {}, "normalized": None},
        "totals": {"printed_service_amount": "10.00",
                   "printed_payer_total": "10.00",
                   "printed_patient_total": "0.00",
                   "printed_grand_total": "10.00",
                   "payer_section_sum": "10.00",
                   "patient_section_sum": "0.00",
                   "sections_sum": "10.00", "item_count": 1,
                   "department_records": 1, "department_count_page1": 1,
                   "page1_department_sum": "10.00"},
        "departments": [{
            "name": "IP Pharmacy", "section": "payer", "pages": [3],
            "printed_subtotals": [], "printed_dept_total": "10.00",
            "computed_total": "10.00",
            "items": [{
                "department": "IP Pharmacy", "section": "payer",
                "sl_no": "1", "service_code": "800001",
                "description_raw": "", "item_name": "SYNTHETIC CGHS ITEM",
                "hsn": "30049099", "pmis_reference": "600000001",
                "alias_parts": [], "doctor_raw": "", "start_date_raw": "",
                "end_date_raw": "", "qty_raw": "1.00", "unit": "TAB",
                "qty": "1.00", "unit_rate_raw": "10.00",
                "unit_rate": "10.00", "discount_pct_raw": "",
                "amount_raw": "10.00", "amount": "10.00", "raw_text": "",
                "source_page": 3, "confidence": "high", "review": "ok",
                "check": "no_check", "group_name": "",
            }],
        }],
        "stats": {"department_count": 1, "item_count": 1},
        "warnings": [],
    }
    rw_ext = extract(env, "railway", build_railway_fixture_pdf())

    cghs_id = save_claim(env, {
        "scheme": "cghs", "title": "Phase 9 iso cghs",
        "patient": {"patient_name": "SYNTHETIC CGHS PATIENT"},
        "portal_raw": "SYNTHETIC CGHS PORTAL PASTE", "extraction": cghs_ext,
    })
    rw_id = save_claim(env, {
        "scheme": "railway", "title": "Phase 9 iso railway",
        "patient": {"patient_name": PATIENT_NAME},
        "portal_raw": "SYNTHETIC RAILWAY PORTAL PASTE", "extraction": rw_ext,
    })

    # correct scheme reads its own claim
    assert env.client.get(f"/api/claims/cghs/{cghs_id}").status_code == 200
    assert env.client.get(f"/api/claims/railway/{rw_id}").status_code == 200

    # cross-scheme reads are refused in BOTH directions
    assert env.client.get(f"/api/claims/railway/{cghs_id}").status_code == 404
    assert env.client.get(f"/api/claims/cghs/{rw_id}").status_code == 404

    # and no claim payload leaks the other scheme's data
    cghs_claim = load_claim(env, cghs_id, scheme="cghs")
    rw_claim = load_claim(env, rw_id, scheme="railway")
    assert cghs_claim["portal_paste"]["scheme"] == "cghs"
    assert rw_claim["portal_paste"]["scheme"] == "railway"
    assert "RAILWAY PORTAL" not in json.dumps(cghs_claim)
    assert "CGHS PORTAL" not in json.dumps(rw_claim)


# ---------------------------------------------------------------------------
# 10 — saving one scheme never modifies the other
# ---------------------------------------------------------------------------

def test_saving_one_scheme_never_modifies_the_other(env):
    def snapshot(scheme):
        r = env.client.get(f"/api/claims?scheme={scheme}")
        assert r.status_code == 200, r.get_data(as_text=True)
        return [(c["claim_id"], c["updated_at"], c["title"])
                for c in r.get_json()["claims"]]

    rw_before = snapshot("railway")

    # save a fresh CGHS claim -> Railway list untouched
    save_claim(env, {
        "scheme": "cghs", "title": "Phase 9 write isolation",
        "patient": {"patient_name": "SYNTHETIC CGHS PATIENT"},
        "portal_raw": "", "extraction": None,
    })
    assert snapshot("railway") == rw_before

    # re-baseline CGHS after our own save, then a Railway save must not
    # touch any CGHS entry (ids, timestamps, titles all stable)
    cghs_mid = snapshot("cghs")
    save_claim(env, {
        "scheme": "railway", "title": "Phase 9 write isolation rw",
        "patient": {"patient_name": PATIENT_NAME},
        "portal_raw": "", "extraction": None,
    })
    assert snapshot("cghs") == cghs_mid
    # and the Railway list only gained the claim we just saved
    rw_after = snapshot("railway")
    assert len(rw_after) == len(rw_before) + 1


# ---------------------------------------------------------------------------
# 11 — Railway catalogue import never changes CGHS rate matching
# ---------------------------------------------------------------------------

def test_cghs_rate_match_unaffected_by_railway_catalogue(env):
    cghs_ext = {
        "source": {"filename": "SYNTHETIC-CGHS-MATCH.pdf",
                   "sha256": "e" * 64, "pages": 3, "scheme": "cghs"},
        "patient": {}, "bill": {},
        "finance": {"fields": {}, "normalized": None},
        "totals": {},
        "departments": [{
            "name": "IP Pharmacy", "section": "payer", "pages": [3],
            "printed_subtotals": [], "printed_dept_total": None,
            "computed_total": "0.00",
            "items": [{
                "department": "IP Pharmacy", "section": "payer",
                "sl_no": "1", "service_code": "",
                "description_raw": "SYNTHETIC MATCH ITEM ( HSN:30049099 ) "
                                   "(PMIS500000001 )",
                "item_name": "SYNTHETIC MATCH ITEM",
                "hsn": "30049099", "pmis_reference": "500000001",
                "alias_parts": [], "doctor_raw": "", "start_date_raw": "",
                "end_date_raw": "", "qty_raw": "1.00", "unit": "TAB",
                "qty": "1.00", "unit_rate_raw": "0.00", "unit_rate": "0.00",
                "discount_pct_raw": "", "amount_raw": "0.00",
                "amount": "0.00", "raw_text": "", "source_page": 3,
                "confidence": "high", "review": "ok", "check": "no_check",
                "group_name": "",
            }],
        }],
        "stats": {"department_count": 1, "item_count": 1},
        "warnings": [],
    }

    def cghs_match():
        r = env.client.post("/api/rates/match",
                            {"extraction": cghs_ext, "scheme": "cghs",
                             "ward": "semi"})
        assert r.status_code == 200, r.get_data(as_text=True)
        return r.get_json()

    before = cghs_match()
    before_text = json.dumps(before, sort_keys=True)

    # import a Railway CSV with brand-new codes
    r = env.client.post("/api/catalogue/railway/import", {
        "csv_text": ("code,description,Speciality,Rate A,Rate B\n"
                     "RW901,SYNTHETIC PHASE9 MATCH GUARD,Surgery,10.00,20.00\n"),
        "source": "phase9-guard.csv", "commit": True})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["applied"] == 1

    after = cghs_match()
    # identical CGHS result: no Railway record read, no Railway code shown
    assert json.dumps(after, sort_keys=True) == before_text
    assert "RW901" not in json.dumps(after)


# ---------------------------------------------------------------------------
# 12 — Railway rate matching stays pending with zero CGHS data
# ---------------------------------------------------------------------------

def test_railway_rate_match_pending_with_zero_cghs_data(env):
    ext = extract(env, "railway", build_railway_fixture_pdf())
    r = env.client.post("/api/rates/match",
                        {"extraction": ext, "scheme": "railway",
                         "ward": "semi"})
    assert r.status_code == 200, r.get_data(as_text=True)
    data = r.get_json()
    raw = r.get_data(as_text=True)
    # production never enabled; no CGHS catalogue record reachable
    assert data["production_enabled"] is False
    assert "base_rate_column" not in data
    assert "CN0" not in raw                      # no CGHS catalogue codes
    assert data["stats"].get("ward_calculated", 0) == 0
    # every item visibly pending (nothing silently calculated)
    for it in data.get("items", []):
        calc = it.get("calc") or {}
        assert calc.get("calculated_amount") in (None, ""), calc
        assert calc.get("status") != "calculated", calc
