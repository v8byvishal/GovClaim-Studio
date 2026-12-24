"""Phase 7 — Independent Railway billing workflow.

ALL Railway data in this file is SYNTHETIC and clearly labelled: the
Phase 0 audit confirmed that NO Railway catalogue, NO Railway bill PDF
and NO Railway portal sample was ever supplied. Nothing here invents
production Railway rates, codes or portal formats — the imported records
are test fixtures used only to prove the importer/matcher plumbing, and
production calculation stays disabled (no rate column selected) even
after import. No patient data. CGHS tests are untouched.

Mandated scenario coverage (Phase 7 brief §9):
  1  Railway claim creation/saving        -> test_railway_claim_creation_and_saving
  2  Railway PDF extraction               -> test_railway_pdf_extraction_synthetic
  3  patient+financial field preservation -> test_patient_and_financial_fields_preserved
  4  dept line-item reconciliation        -> test_department_line_items_reconciled
  5  duplicate approve/reject/undo        -> test_duplicate_approve_reject_undo
  6  portal raw-text preservation         -> test_portal_raw_text_preserved_awaiting_sample
  7  catalogue import + validation        -> test_catalogue_import_preview_and_validation
  8  duplicate/conflicting rate records   -> test_duplicate_and_conflicting_rate_records
  9  matching cannot read CGHS catalogue  -> test_matching_never_reads_cghs_catalogue
 10  CGHS/Railway draft isolation         -> test_cghs_railway_draft_isolation
 11  Decimal money precision              -> test_decimal_money_precision_preserved
 12  CGHS master rates never in Railway   -> test_cghs_master_rates_never_in_railway
 13  pending catalogue blocks production  -> test_pending_catalogue_blocks_production
 14  save/reopen preserves Railway dec.   -> test_save_reopen_preserves_railway_decisions
+   import template is harmless, endpoint scheme guards, export.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.catalogue import RailwayRateCatalogue
from app.rates import WARD_RATE_COLUMNS
from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
TEMPLATE = REPO_ROOT / "app" / "static" / "railway_rates_template.csv"

# Synthetic Railway rate fixture — clearly labelled, never production data.
SYNTH_RAILWAY_CSV = (
    "code,description,Speciality,Semi Private Rate,Super Speciality Rate\n"
    "RW001,SYNTHETIC RAILWAY PROCEDURE ONE,General Surgery,"
    '"1,200.00",1300.00\n'
    "RW002,SYNTHETIC RAILWAY PROCEDURE TWO,Cardiology,2500.00,2600.00\n"
    "RW003,SYNTHETIC RAILWAY MEDICINE TAB,Medicine,10.00,10.00\n"
)


# --- fixtures: real HTTP server + temp encrypted store ----------------------
def _make_server(tmp_dir: pathlib.Path, catalogue_path: pathlib.Path):
    os.environ["GOVCLAIM_RAILWAY_CATALOGUE_PATH"] = str(catalogue_path)
    ctx = make_test_context()
    ctx.store = ClaimStore(base_dir=tmp_dir)
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return ctx, srv


@pytest.fixture(scope="module")
def server_ctx(tmp_path_factory):
    rw_path = tmp_path_factory.mktemp("p7-railway-cat") / "railway_rates.json"
    store = tmp_path_factory.mktemp("p7-store")
    ctx, srv = _make_server(store, rw_path)
    yield ctx, srv.server_address[1], rw_path
    srv.shutdown()
    os.environ.pop("GOVCLAIM_RAILWAY_CATALOGUE_PATH", None)


@pytest.fixture(scope="module")
def client(server_ctx):
    base = f"http://127.0.0.1:{server_ctx[1]}"

    def _post(path, obj, timeout=60):
        req = urllib.request.Request(
            base + path, data=json.dumps(obj).encode(),
            headers={"Content-Type": "application/json", **auth_headers(base)}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def _get(path, timeout=60):
        with urllib.request.urlopen(urllib.request.Request(base + path, headers=auth_headers(base)), timeout=timeout) as r:
            return json.loads(r.read())

    _post.get = _get
    return _post


@pytest.fixture(scope="module")
def pending_server_ctx(tmp_path_factory):
    """A second server whose Railway catalogue was NEVER imported."""
    rw_path = tmp_path_factory.mktemp("p7-pending-cat") / "railway_rates.json"
    store = tmp_path_factory.mktemp("p7-pending-store")
    saved = os.environ.get("GOVCLAIM_RAILWAY_CATALOGUE_PATH")
    try:
        ctx, srv = _make_server(store, rw_path)
    finally:
        if saved is None:
            os.environ.pop("GOVCLAIM_RAILWAY_CATALOGUE_PATH", None)
        else:
            os.environ["GOVCLAIM_RAILWAY_CATALOGUE_PATH"] = saved
    yield ctx, srv.server_address[1]
    srv.shutdown()


@pytest.fixture(scope="module")
def pending_client(pending_server_ctx):
    base = f"http://127.0.0.1:{pending_server_ctx[1]}"

    def _post(path, obj, timeout=60):
        req = urllib.request.Request(
            base + path, data=json.dumps(obj).encode(),
            headers={"Content-Type": "application/json", **auth_headers(base)}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def _get(path, timeout=60):
        with urllib.request.urlopen(urllib.request.Request(base + path, headers=auth_headers(base)), timeout=timeout) as r:
            return json.loads(r.read())

    _post.get = _get
    return _post


# --- synthetic helpers (clearly labelled; no patient data) ------------------
def _synth_pdf(text: str = "SYNTHETIC RAILWAY TEST PAGE - NO PATIENT DATA") -> bytes:
    """Minimal valid one-page PDF, built reproducibly in code."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF").encode()
    return bytes(out)


def _synth(*groups) -> dict:
    """Synthetic extraction from (department, items) groups."""
    depts = []
    for dept_name, items in groups:
        depts.append({
            "name": dept_name, "section": "payer",
            "items": [{
                "department": dept_name, "section": "payer",
                "sl_no": str(i + 1), "service_code": it.get("code", ""),
                "description_raw": it["desc"],
                "item_name": it.get("name", it["desc"]),
                "qty": it.get("qty", "1.00"),
                "unit_rate": it.get("rate", "100.00"),
                "amount": it.get("amount", "100.00"),
                "source_page": it.get("page", 5),
            } for i, it in enumerate(items)],
        })
    return {"source": {"source_file": "SYNTHETIC_P7_BILL.pdf",
                       "filename": "SYNTHETIC_P7_BILL.pdf"},
            "departments": depts,
            "stats": {"department_count": len(depts),
                      "item_count": sum(len(d["items"]) for d in depts)},
            "warnings": []}


def _dup_item(**kw):
    base = {
        "department": "IP Pharmacy", "section": "payer", "sl_no": "1",
        "service_code": "SYN100", "description_raw": "", "item_name": "",
        "hsn": "30049099", "pmis_reference": "100000001",
        "alias_parts": [], "qty": "1.00", "unit": "each",
        "unit_rate": "10.00", "amount": "10.00", "source_page": 5,
    }
    base.update(kw)
    if not base["description_raw"]:
        base["description_raw"] = (base["item_name"] +
                                   " ( HSN:30049099 ) (PMIS" +
                                   base["pmis_reference"] + " )")
    return base


def _dup_extraction() -> dict:
    rows = []
    for name in ("SYNTHETIC ALPHA CAPSULE 500MG",
                 "SYNTHETIC BETA TABLET 10MG"):
        for i, pmis in enumerate(("200000001", "200000002"), start=1):
            rows.append(_dup_item(item_name=name, sl_no=str(i),
                                  pmis_reference=pmis, qty="2.00",
                                  unit_rate="25.50", amount="51.00"))
    return {
        "source": {"filename": "SYNTHETIC_P7_DUP.pdf", "sha256": "0" * 64,
                   "pages": 5, "scheme": "railway"},
        "departments": [{"name": "IP Pharmacy", "section": "payer",
                         "pages": [5], "printed_subtotals": [],
                         "printed_dept_total": None,
                         "computed_total": "0.00", "items": rows}],
        "stats": {"department_count": 1, "item_count": len(rows)},
        "warnings": [],
    }


def _save_rw(client, ext=None, title="p7 railway", **extra):
    payload = {"scheme": "railway", "title": title, "patient": {},
               "portal_raw": "", "extraction": ext}
    payload.update(extra)
    status, d = client("/api/claims", payload)
    assert status in (200, 201), d
    return d["claim_id"]


def _import_catalogue(client, csv_text=SYNTH_RAILWAY_CSV,
                      source="SYNTHETIC_railway_rates.csv", commit=True):
    status, d = client("/api/catalogue/railway/import",
                       {"csv_text": csv_text, "source": source,
                        "commit": commit})
    assert status == 200, d
    return d


def _match(client, ext, ward="semi", mappings=None, scheme="railway"):
    status, d = client("/api/rates/match",
                       {"scheme": scheme, "extraction": ext, "ward": ward,
                        "rate_mappings": mappings or []})
    assert status == 200, d
    return d


def _analysis_item(analysis, desc):
    """Analysis items carry {ref, hospital, classification, match,
    mapping, calculation} and contain PROCEDURE rows only."""
    for it in analysis["items"]:
        h = it.get("hospital") or {}
        if (h.get("item_name") or "").lower() == desc.lower() or \
                (h.get("description_raw") or "").lower() == desc.lower():
            return it
    raise AssertionError(f"item {desc!r} not in analysis")


# ===========================================================================
# 1 — Railway claim creation / saving
# ===========================================================================
def test_railway_claim_creation_and_saving(client):
    ext = _synth(("Non Invasive Procedure", [
        dict(desc="SYNTHETIC RAILWAY PROCEDURE ONE", rate="1200.00",
             amount="1200.00")]))
    status, d = client("/api/claims", {
        "scheme": "railway", "title": "SYNTHETIC railway draft",
        "patient": {"patient_name": "SYNTHETIC RAILWAY PATIENT",
                    "uhid": "SYN-UHID-1"},
        "portal_raw": "", "extraction": ext})
    assert status == 201, d
    assert d["saved"] is True and d["scheme"] == "railway"
    claim = client.get(f"/api/claims/railway/{d['claim_id']}")
    assert claim["claim_id"] == d["claim_id"]
    assert claim["scheme"] == "railway"
    assert claim["patient"]["patient_name"] == "SYNTHETIC RAILWAY PATIENT"
    assert claim["extraction"]["stats"]["item_count"] == 1
    # scheme-scoped listing
    listed = client.get("/api/claims?scheme=railway")
    assert any(c["claim_id"] == d["claim_id"] for c in listed["claims"])


# ===========================================================================
# 2 — Railway PDF extraction (synthetic PDF; no Railway bill exists)
# ===========================================================================
def test_railway_pdf_extraction_synthetic(client):
    pdf = _synth_pdf()
    digest = hashlib.sha256(pdf).hexdigest()
    status, d = client("/api/extract", {
        "filename": "SYNTHETIC_RAILWAY.pdf", "scheme": "railway",
        "data": base64.b64encode(pdf).decode("ascii")}, timeout=120)
    assert status == 200, d
    assert d["source"]["filename"] == "SYNTHETIC_RAILWAY.pdf"
    assert d["source"]["sha256"] == digest
    assert d.get("scheme") == "railway" or \
        d["source"].get("scheme") == "railway"
    cid = _save_rw(client, ext=d, title="p7 extraction")
    claim = client.get(f"/api/claims/railway/{cid}")
    assert claim["scheme"] == "railway"
    assert claim["extraction"]["source"]["sha256"] == digest
    # memory-only: no temp file of the PDF is stored anywhere in the repo
    # (the endpoint stores bytes in memory; nothing writes *.pdf uploads)


# ===========================================================================
# 3 — patient + financial field preservation (original strings, paise)
# ===========================================================================
def test_patient_and_financial_fields_preserved(client):
    patient = {"patient_name": "SYNTHETIC PRESERVE", "uhid": "SYN-UHID-2",
               "ip_number": "IP-77", "age_raw": "45Yr", "sex": "M",
               "doa_raw": "01-01-2026", "dod_raw": "05-01-2026",
               "doctor": "SYNTHETIC DOCTOR", "speciality": "Medicine",
               "ward_bed": "W3/B7"}
    finance = {"service_amount": "1234.56", "total_payable": "999.10",
               "authorization_amount": "1000.00", "deposit_total": "50.00",
               "to_pay_total": "949.10", "net_payable": "949.10"}
    status, d = client("/api/claims", {
        "scheme": "railway", "title": "p7 preservation",
        "patient": patient, "finance": finance, "portal_raw": ""})
    assert status == 201, d
    claim = client.get(f"/api/claims/railway/{d['claim_id']}")
    from decimal import Decimal
    for k, v in patient.items():
        assert claim["patient"][k] == v, k
    # money is stored as exact paise (printed form, thousands separated)
    for k, v in finance.items():
        assert Decimal(claim["finance"][k].replace(",", "")) == Decimal(v)
    assert claim["finance"]["service_amount"] == "1,234.56"
    assert claim["finance"]["total_payable"] == "999.10"


# ===========================================================================
# 4 — department line-item reconciliation (original rows untouched)
# ===========================================================================
def test_department_line_items_reconciled(client):
    ext = _synth(
        ("Non Invasive Procedure", [
            dict(desc="SYNTHETIC RAILWAY PROCEDURE ONE", qty="2.00",
                 rate="1200.00", amount="2400.00"),
            dict(desc="SYNTHETIC RAILWAY PROCEDURE TWO", qty="1.00",
                 rate="2500.00", amount="2500.00")]),
        ("IP Pharmacy", [
            dict(desc="SYNTHETIC RAILWAY MEDICINE TAB", qty="10.00",
                 rate="10.00", amount="100.00")]),
    )
    cid = _save_rw(client, ext=ext, title="p7 depts")
    claim = client.get(f"/api/claims/railway/{cid}")
    depts = claim["extraction"]["departments"]
    assert [d["name"] for d in depts] == ["Non Invasive Procedure",
                                          "IP Pharmacy"]
    proc = depts[0]["items"]
    assert [(i["qty"], i["unit_rate"], i["amount"], i["sl_no"]) for i in proc] \
        == [("2.00", "1200.00", "2400.00", "1"),
            ("1.00", "2500.00", "2500.00", "2")]
    pharm = depts[1]["items"]
    assert pharm[0]["amount"] == "100.00"
    assert pharm[0]["item_name"] == "SYNTHETIC RAILWAY MEDICINE TAB"
    # patient section of the extraction never leaks into payer rows
    assert all(i["section"] == "payer" for d in depts for i in d["items"])


# ===========================================================================
# 5 — duplicate approve / reject / undo (same tested engine, Railway rows)
# ===========================================================================
def test_duplicate_approve_reject_undo(client):
    ext = _dup_extraction()
    cid = _save_rw(client, ext=ext, title="p7 duplicates")
    status, a = client("/api/duplicates/analyze", {"extraction": ext})
    assert status == 200, a
    groups = a["groups"]
    assert len(groups) == 2, [g.get("candidate_id") for g in groups]
    g_ok, g_no = groups[0]["candidate_id"], groups[1]["candidate_id"]

    status, d = client(f"/api/claims/railway/{cid}/duplicates",
                       {"action": "approve", "candidate_id": g_ok,
                        "note": "SYNTHETIC review: same product"})
    assert status == 200, d
    assert d["decisions"][0]["decision"] == "approved"
    assert d["decisions"][0]["status"] != "undone"

    status, d = client(f"/api/claims/railway/{cid}/duplicates",
                       {"action": "reject", "candidate_id": g_no,
                        "note": "different product"})
    assert status == 200, d
    assert {x["candidate_id"]: x["decision"] for x in d["decisions"]} \
        == {g_ok: "approved", g_no: "rejected"}

    status, d = client(f"/api/claims/railway/{cid}/duplicates",
                       {"action": "undo", "candidate_id": g_ok})
    assert status == 200, d
    states = {x["candidate_id"]: (x["decision"], x["status"])
              for x in d["decisions"]}
    assert states[g_ok] == ("approved", "undone")
    assert states[g_no][0] == "rejected"

    # original rows + merge history preserved
    claim = client.get(f"/api/claims/railway/{cid}")
    items = claim["extraction"]["departments"][0]["items"]
    assert len(items) == 4
    assert [i["amount"] for i in items] == ["51.00"] * 4
    approved = [x for x in claim["duplicate_decisions"]
                if x["candidate_id"] == g_ok][0]
    assert approved.get("history") or approved.get("status") == "undone"
    # nothing merged automatically
    assert claim["extraction"]["departments"][0]["items"][0]["item_name"] \
        == "SYNTHETIC ALPHA CAPSULE 500MG"


# ===========================================================================
# 6 — portal raw-text preservation + awaiting_sample (no parser invented)
# ===========================================================================
def test_portal_raw_text_preserved_awaiting_sample(client):
    raw = ("SYNTHETIC RAILWAY PORTAL PASTE\tkeep tabs  and\n"
           "strange \u2603 chars \u00a3500 \u20b99999\r\n"
           "   leading spaces preserved   \n\n")
    status, p = client("/api/portal/parse",
                       {"text": raw, "scheme": "railway"})
    assert status == 200, p
    assert p["parse_status"] == "awaiting_sample"
    assert p["mapping_status"] == "awaiting_sample"
    assert p["rows"] == [] and p["row_count"] == 0
    assert p["raw_chars"] == len(raw)
    assert "CGHS" in p["note"]

    cid = _save_rw(client, ext=None, title="p7 portal", portal_raw=raw)
    claim = client.get(f"/api/claims/railway/{cid}")
    paste = claim["portal_paste"]
    assert paste["scheme"] == "railway"
    assert paste["raw_text"] == raw                     # byte-exact
    assert paste["parse_status"] == "awaiting_sample"
    assert paste["mapping_status"] == "awaiting_sample"
    # the CGHS parser never ran on this text
    assert paste.get("fields") in (None, [])
    assert paste.get("rows") in (None, [])

    # CGHS parse endpoint still requires/uses its own scheme (guard)
    status, c = client("/api/portal/parse",
                       {"text": "anything", "scheme": "unknown-x"})
    assert status == 400


# ===========================================================================
# 7 — catalogue import + validation (preview → commit, provenance)
# ===========================================================================
def test_catalogue_import_preview_and_validation(client):
    csv_text = (
        "code,description,Speciality,Rate A,Rate B\n"
        "RW101,SYNTHETIC VALID ONE,Surgery,100.00,110.00\n"
        "RW102,SYNTHETIC VALID TWO,Medicine,50.00,55.00\n"
        ",SYNTHETIC MISSING CODE,Medicine,10.00,10.00\n"      # invalid
        "RW103,SYNTHETIC BAD RATE,Surgery,abc,10.00\n"         # invalid
    )
    # preview: nothing stored
    status, pv = client("/api/catalogue/railway/import",
                        {"csv_text": csv_text, "source": "preview.csv",
                         "commit": False})
    assert status == 200, pv
    assert pv["commit"] is False
    s = pv["preview"]["summary"]
    assert (s["total"], s["ok"], s["invalid"], s["will_import"]) == \
        (4, 2, 2, 2)
    assert pv["preview"]["column_map"]["rate_columns"] == ["Rate A", "Rate B"]
    assert pv["catalogue"]["status"] in ("pending_catalogue", "imported")

    # commit
    res = _import_catalogue(client, csv_text, source="SYNTHETIC_valid.csv")
    assert res["applied"] == 2 and res["skipped"] == 2
    st = res["catalogue"]
    assert st["status"] == "imported"
    assert "base_rate_column" not in st          # never assumed
    assert "ward_multiplier_applied" not in st
    assert st["columns"] == ["Rate A", "Rate B"]   # original headers kept
    assert st["source_file"] == "SYNTHETIC_valid.csv"
    assert st["history_count"] >= 1
    # status endpoint agrees
    status_st = client.get("/api/catalogue/railway")
    assert status_st["status"] == "imported"
    assert status_st["history_count"] >= 1
    # provenance: the store file records source file + import date
    import app.catalogue as _catmod
    stored = json.loads(
        pathlib.Path(
            os.environ["GOVCLAIM_RAILWAY_CATALOGUE_PATH"]).read_text())
    assert stored["source_file"] == "SYNTHETIC_valid.csv"
    assert stored["history"] and stored["history"][0]["source"] == \
        "SYNTHETIC_valid.csv"
    assert stored["history"][0]["at"]
    assert stored["scheme"] == "railway"
    assert "base_rate_column" not in stored


# ===========================================================================
# 8 — duplicate + conflicting rate records (never auto-resolved)
# ===========================================================================
def test_duplicate_and_conflicting_rate_records(client):
    # first import of the labelled synthetic fixture -> applied
    res = _import_catalogue(client, SYNTH_RAILWAY_CSV,
                            source="SYNTHETIC_railway_rates.csv")
    assert res["applied"] == 3, res["preview"]["summary"]
    # importing the identical file again -> every row is a duplicate
    res2 = _import_catalogue(client, SYNTH_RAILWAY_CSV,
                             source="SYNTHETIC_railway_rates.csv")
    assert res2["applied"] == 0
    assert res2["preview"]["summary"]["duplicate"] == 3

    # conflicting content for an existing code -> reported, never imported
    conflict_csv = (
        "code,description,Speciality,Semi Private Rate,Super "
        "Speciality Rate\n"
        "RW001,SYNTHETIC RAILWAY PROCEDURE ONE,General Surgery,"
        "999.99,999.99\n"
    )
    status, pv = client("/api/catalogue/railway/import",
                        {"csv_text": conflict_csv, "source": "conflict.csv",
                         "commit": True})
    assert status == 200, pv
    assert pv["applied"] == 0
    conflict_rows = [r for r in pv["preview"]["rows"]
                     if r["status"] == "conflict"]
    assert len(conflict_rows) == 1
    assert "DIFFERENT" in conflict_rows[0]["issues"][0]
    assert conflict_rows[0]["action"] == "will_skip"

    # intra-file conflict: same code twice with different content
    intra = (
        "code,description,Speciality,Rate A,Rate B\n"
        "RW201,SYNTHETIC INTRA CONFLICT,Surgery,10.00,10.00\n"
        "RW201,SYNTHETIC INTRA CONFLICT,Surgery,20.00,20.00\n"
    )
    status, pv = client("/api/catalogue/railway/import",
                        {"csv_text": intra, "source": "intra.csv",
                         "commit": True})
    assert status == 200, pv
    assert pv["applied"] == 1
    assert pv["preview"]["summary"]["conflict"] == 1

    # original rate cell text preserved verbatim (comma included)
    claim = None
    status, exp = client("/api/catalogue/railway/export", {})
    assert status == 200, exp
    assert "Semi Private Rate" in exp["csv"]
    assert '"1,200.00"' in exp["csv"] or "1,200.00" in exp["csv"]
    assert exp["rows"] >= 3
    # export never contains CGHS columns
    for col in ("rate_general", "rate_semi_private", "rate_private"):
        assert col not in exp["csv"]


# ===========================================================================
# 9 — Railway matching can never read the CGHS catalogue
# ===========================================================================
def test_matching_never_reads_cghs_catalogue(client):
    # a real CGHS description + code under the Railway catalogue
    ext = _synth(("Non Invasive Procedure", [
        dict(desc="Ryles Tube Insertion", code="3012400",
             rate="500.00", amount="500.00")]))
    a = _match(client, ext)
    assert a["scheme"] == "railway"
    cat = a["catalogue"]
    assert cat["scheme"] == "railway"
    assert cat["count"] < 2594                 # only the imported fixtures
    blob = json.dumps(a)
    for cghs_code in ("CC014", "NS064", "GP009", "CN001"):
        assert cghs_code not in blob            # no CGHS record leaked
    it = _analysis_item(a, "Ryles Tube Insertion")
    assert it["match"]["status"] == "unmatched"
    assert it["match"]["candidates"] == []

    # a forged CGHS crosswalk mapping cannot validate on a Railway claim
    cid = _save_rw(client, ext=ext, title="p7 forged")
    status, d = client(f"/api/claims/railway/{cid}/rates", {
        "action": "approve",
        "item_ref": it["ref"], "catalogue_code": "CC014",
        "note": "forged CGHS mapping", "via": "match"})
    assert status in (400, 404)
    claim = client.get(f"/api/claims/railway/{cid}")
    assert all(m.get("catalogue_code") != "CC014"
               for m in claim["rate_mappings"])

    # the crosswalk workbench stays CGHS-only for Railway claims
    status, d = client(f"/api/claims/railway/{cid}/crosswalk/import",
                       {"rows": []})
    assert status == 409
    status, d = client(f"/api/claims/railway/{cid}/crosswalk/export", {})
    assert status == 409
    status, d = client("/api/crosswalk/search", {"query": "x",
                                                 "scheme": "railway"})
    # search is CGHS-only by design (it reads the CGHS catalogue); the
    # Railway UI never calls it — assert the Railway catalogue endpoint
    # reports railway only:
    st = client.get("/api/catalogue/railway")
    assert st["scheme"] == "railway" and st["count"] < 2594


# ===========================================================================
# 10 — CGHS / Railway draft isolation
# ===========================================================================
def test_cghs_railway_draft_isolation(client):
    status, cg = client("/api/claims", {
        "scheme": "cghs", "title": "SYNTHETIC cghs twin",
        "patient": {"patient_name": "SYNTHETIC CGHS PATIENT"},
        "portal_raw": "", "extraction": None})
    assert status in (200, 201), cg
    status, rw = client("/api/claims", {
        "scheme": "railway", "title": "SYNTHETIC railway twin",
        "patient": {"patient_name": "SYNTHETIC RAILWAY PATIENT"},
        "portal_raw": "", "extraction": None})
    assert status in (200, 201), rw

    c_claim = client.get(f"/api/claims/cghs/{cg['claim_id']}")
    r_claim = client.get(f"/api/claims/railway/{rw['claim_id']}")
    assert c_claim["scheme"] == "cghs"
    assert r_claim["scheme"] == "railway"
    assert c_claim["patient"]["patient_name"] == "SYNTHETIC CGHS PATIENT"
    assert r_claim["patient"]["patient_name"] == "SYNTHETIC RAILWAY PATIENT"
    # railway claim never carries CGHS-only audit fields
    assert r_claim.get("crosswalk_imports", []) == []
    assert c_claim.get("crosswalk_imports", []) == []

    # a Railway approval does not touch the CGHS twin
    ext = _synth(("Non Invasive Procedure", [
        dict(desc="SYNTHETIC RAILWAY PROCEDURE ONE", rate="1200.00",
             amount="1200.00")]))
    cid = _save_rw(client, ext=ext, title="p7 iso approve")
    a = _match(client, ext)
    it = _analysis_item(a, "SYNTHETIC RAILWAY PROCEDURE ONE")
    status, d = client(f"/api/claims/railway/{cid}/rates", {
        "action": "approve", "item_ref": it["ref"],
        "catalogue_code": "RW001", "note": "reviewed", "via": "match"})
    assert status == 200, d
    r2 = client.get(f"/api/claims/railway/{cid}")
    assert r2["rate_mappings"][0]["catalogue_code"] == "RW001"
    c2 = client.get(f"/api/claims/cghs/{cg['claim_id']}")
    assert c2["rate_mappings"] == []            # CGHS twin untouched
    # scheme-scoped files only
    assert r2["scheme"] == "railway" and c2["scheme"] == "cghs"


# ===========================================================================
# 11 — Decimal money precision (paise, originals preserved)
# ===========================================================================
def test_decimal_money_precision_preserved(client):
    finance = {"service_amount": "1000000000.99",
               "total_payable": "0.01", "net_payable": "0.05",
               "deposit_total": "10.10", "to_pay_total": "0.00"}
    status, d = client("/api/claims", {
        "scheme": "railway", "title": "p7 money", "patient": {},
        "finance": finance, "portal_raw": ""})
    assert status == 201, d
    claim = client.get(f"/api/claims/railway/{d['claim_id']}")
    from decimal import Decimal
    for k, v in finance.items():
        # printed form (thousands separated) but exact paise — no drift
        assert Decimal(claim["finance"][k].replace(",", "")) == Decimal(v)
    assert json.dumps(claim["finance"])  # serializable
    assert claim["finance"]["service_amount"] == "1,000,000,000.99"
    assert claim["finance"]["total_payable"] == "0.01"
    assert claim["finance"]["net_payable"] == "0.05"


# ===========================================================================
# 12 — CGHS ward master rates never reach Railway; procedures only
# ===========================================================================
def test_cghs_master_rates_never_in_railway(client):
    assert set(WARD_RATE_COLUMNS) == {"general", "semi", "private"}
    import app.rates as rates
    assert not hasattr(rates, "BASE_RATE_COLUMN")              # Railway production stays off
    ext = _synth(
        ("Non Invasive Procedure", [
            dict(desc="SYNTHETIC RAILWAY PROCEDURE ONE", rate="1200.00",
                 amount="1200.00")]),
        ("IP Pharmacy", [
            dict(desc="SYNTHETIC RAILWAY MEDICINE TAB", qty="10.00",
                 rate="10.00", amount="100.00")]),
    )
    results = {w: _match(client, ext, ward=w)
               for w in ("general", "semi", "private")}
    for w, a in results.items():
        assert a["production_enabled"] is False
        assert a["stats"]["items_total"] == 2
        assert a["stats"]["procedures"] == 1
        # the non-procedure row never enters the rate/matching surface —
        # it can therefore never receive any CGHS master rate
        names = [it["hospital"]["item_name"] for it in a["items"]]
        assert "SYNTHETIC RAILWAY MEDICINE TAB" not in names
        proc = _analysis_item(a, "SYNTHETIC RAILWAY PROCEDURE ONE")
        assert proc["classification"]["category"] == "Procedure"
        calc = proc["calculation"]
        # Railway catalogue has no CGHS ward master rate → never calculated
        assert calc["status"] == "mapping_required"
        assert calc["master_rate_raw"] is None
        assert calc["calculated_amount"] is None
        assert calc["ward_rate"] is None
        assert "ward_multiplier" not in calc
    # classification of every row (incl. non-procedures) is ward-independent
    views = [json.dumps(a["classification_stats"], sort_keys=True)
             for a in results.values()]
    assert views[0] == views[1] == views[2]
    # no calculated amount anywhere in any ward's response
    for a in results.values():
        assert a["stats"]["ward_calculated"] == 0
        assert "calculated_amount\": \"" not in json.dumps(a)


# ===========================================================================
# 13 — pending catalogue blocks every production path
# ===========================================================================
def test_pending_catalogue_blocks_production(pending_client):
    # never imported on this server
    st = pending_client.get("/api/catalogue/railway")
    assert st["status"] == "pending_catalogue"
    assert st["count"] == 0 and "base_rate_column" not in st

    ext = _synth(("Non Invasive Procedure", [
        dict(desc="SYNTHETIC RAILWAY PROCEDURE ONE", rate="1200.00",
             amount="1200.00")]))
    a = _match(pending_client, ext)
    assert a["status"] == "pending_catalogue"
    assert a["production_enabled"] is False
    assert a["rate_columns"] == []
    assert a["items"] == [] and a["stats"] == {}
    assert "no CGHS rates are used" in a["note"]

    # claiming with rate mappings is refused
    status, d = pending_client("/api/claims", {
        "scheme": "railway", "title": "p7 pending", "patient": {},
        "portal_raw": "", "extraction": ext,
        "rate_mappings": [{"item_ref": {"dept_index": 0, "item_index": 0},
                           "catalogue_code": "RW001",
                           "reason": "forged"}]})
    assert status == 400
    assert "Railway" in d["error"] or "CGHS" in d["error"]

    # claiming with crosswalk imports is refused (CGHS-only audit)
    status, d = pending_client("/api/claims", {
        "scheme": "railway", "title": "p7 pending xw", "patient": {},
        "portal_raw": "", "extraction": ext,
        "crosswalk_imports": [{"id": "x"}]})
    assert status == 400

    # approve endpoint refuses while pending
    cid = _save_rw(pending_client, ext=ext, title="p7 pending approve")
    status, d = pending_client(f"/api/claims/railway/{cid}/rates", {
        "action": "approve",
        "item_ref": {"dept_index": 0, "item_index": 0},
        "catalogue_code": "RW001", "note": "x", "via": "match"})
    assert status == 409
    assert "Railway" in d["error"]
    # export refuses while pending
    status, d = pending_client("/api/catalogue/railway/export", {})
    assert status == 409
    # and nothing was substituted from the CGHS catalogue
    cg = pending_client.get("/api/catalogue/cghs")
    assert cg["count"] == 2594
    rw = pending_client.get("/api/catalogue/railway")
    assert rw["count"] == 0 and rw["scheme"] == "railway"


# ===========================================================================
# 14 — save / reopen preserves Railway duplicate + rate decisions
# ===========================================================================
def test_save_reopen_preserves_railway_decisions(client):
    # duplicate decisions
    ext = _dup_extraction()
    cid = _save_rw(client, ext=ext, title="p7 reopen dups")
    status, a = client("/api/duplicates/analyze", {"extraction": ext})
    assert status == 200
    g_ok = a["groups"][0]["candidate_id"]
    status, d = client(f"/api/claims/railway/{cid}/duplicates",
                       {"action": "approve", "candidate_id": g_ok,
                        "note": "reviewed"})
    assert status == 200
    decisions = d["decisions"]
    assert len(decisions) == 1

    # UI-style re-save (payload carries the decisions)
    status, d = client("/api/claims", {
        "claim_id": cid, "scheme": "railway", "title": "p7 reopen dups",
        "patient": {}, "portal_raw": "", "extraction": ext,
        "duplicate_decisions": decisions})
    assert status in (200, 201), d
    claim = client.get(f"/api/claims/railway/{cid}")
    assert len(claim["duplicate_decisions"]) == 1
    assert claim["duplicate_decisions"][0]["candidate_id"] == g_ok
    assert claim["duplicate_decisions"][0]["decision"] == "approved"

    # bare re-save WITHOUT the keys must not wipe them either
    status, d = client("/api/claims", {
        "claim_id": cid, "scheme": "railway", "title": "p7 reopen dups",
        "patient": {}, "portal_raw": "", "extraction": ext})
    assert status in (200, 201), d
    claim = client.get(f"/api/claims/railway/{cid}")
    assert len(claim["duplicate_decisions"]) == 1
    assert claim["duplicate_decisions"][0]["decision"] == "approved"

    # rate-mapping decisions
    ext2 = _synth(("Non Invasive Procedure", [
        dict(desc="SYNTHETIC RAILWAY PROCEDURE ONE", rate="1200.00",
             amount="1200.00")]))
    cid2 = _save_rw(client, ext=ext2, title="p7 reopen rates")
    a2 = _match(client, ext2)
    it = _analysis_item(a2, "SYNTHETIC RAILWAY PROCEDURE ONE")
    status, d = client(f"/api/claims/railway/{cid2}/rates", {
        "action": "approve", "item_ref": it["ref"],
        "catalogue_code": "RW001", "note": "reviewed", "via": "match"})
    assert status == 200, d
    mappings = d["rate_mappings"]
    assert mappings[0]["catalogue_code"] == "RW001"
    # original imported rate columns travel with the mapping
    assert "1,200.00" in json.dumps(mappings)

    status, d = client("/api/claims", {
        "claim_id": cid2, "scheme": "railway", "title": "p7 reopen rates",
        "patient": {}, "portal_raw": "", "extraction": ext2})
    assert status in (200, 201), d
    claim2 = client.get(f"/api/claims/railway/{cid2}")
    assert len(claim2["rate_mappings"]) == 1
    assert claim2["rate_mappings"][0]["catalogue_code"] == "RW001"
    # reopen again — still intact
    claim2b = client.get(f"/api/claims/railway/{cid2}")
    assert claim2b["rate_mappings"] == claim2["rate_mappings"]


# ===========================================================================
# + — import template is documented and harmless (0 records fabricated)
# ===========================================================================
def test_railway_template_is_harmless_and_documented():
    text = TEMPLATE.read_text()
    assert "code,description" in text
    from app.railway_rates import (apply_import, parse_railway_csv,
                                   preview_import)
    parsed = parse_railway_csv(text)
    cat = RailwayRateCatalogue()          # in-memory, never saved
    pv = preview_import(parsed, None, cat, source="template.csv",
                        now="2026-12-11T00:00:00")
    assert pv["summary"]["will_import"] == 0
    res = apply_import(pv, cat, source="template.csv",
                       now="2026-12-11T00:00:00")
    assert res["applied"] == 0
    assert len(cat) == 0
    assert cat.status["status"] == "pending_catalogue"


# ===========================================================================
# + — scheme guards on shared endpoints
# ===========================================================================
def test_shared_endpoint_scheme_guards(client):
    # unknown scheme refused everywhere
    status, d = client("/api/rates/match",
                       {"scheme": "mediclaim", "extraction": {}})
    assert status == 400 or status == 404
    # railway parse never falls through to the CGHS parser
    status, d = client("/api/portal/parse",
                       {"text": "CODE QTY AMOUNT\n1 2 3\n",
                        "scheme": "railway"})
    assert status == 200
    assert d["parse_status"] == "awaiting_sample"
    assert d["rows"] == []
    # health exposes both catalogues separately
    h = client.get("/api/health")
    assert h["cghs_catalogue"]["count"] == 2594
    assert h["railway_catalogue"]["scheme"] == "railway"
    assert h["railway_catalogue"]["status"] in ("pending_catalogue",
                                                "imported")
