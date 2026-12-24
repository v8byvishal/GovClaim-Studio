"""CGHS rate matching and procedure-only direct ward master-rate calculation.

All synthetic edge cases; no patient data, no identifying information.
The 2,594-record master catalogue comes from the three ward XLSX workbooks.

Scenario coverage:
  1  all 2,594 master records preserved -> test_all_2594_records_preserved
  2  exact CGHS code match              -> test_exact_code_match
  3  verified exact description match   -> test_exact_description_match
     normalized description match       -> test_normalized_description_match
  4  fuzzy stays a candidate            -> test_fuzzy_stays_candidate
  5  unmatched procedure gets no rate   -> test_unmatched_gets_no_rate
     no rate without approved mapping   -> test_no_rate_without_mapping
  6  conflicting matches flagged        -> test_conflicting_matches_flagged
  7  all three ward master columns kept -> test_three_rate_columns_preserved
  8  direct ward master rates (no math) -> test_ward_master_rates_exact
  9  non-procedures never rated         -> test_non_procedure_never_rated
 10  non-numeric master cells review    -> test_non_numeric_master_requires_review
 11  approval history survives reopen   -> test_approval_history_survives_reopen
 12  originals (hospital/portal) intact -> test_originals_unchanged
 13  CGHS/Railway isolation             -> test_cghs_railway_isolation
+   classification taxonomy (dept-first, keyword-alone never procedure)
+   save-time mapping validation (forged code rejected loudly)
"""
from __future__ import annotations

import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.catalogue import (CGHSRateCatalogue, RATE_COLUMNS, WARD_TO_COLUMN,
                           RailwayRateCatalogue)
from app.rates import (WARD_RATE_COLUMNS,
                       calculate_procedure_rate, classify_item,
                       match_extraction, validate_rate_mappings)
from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
CGHS_JSON = REPO_ROOT / "data" / "catalogue" / "cghs_rates.json"


# --- test fixtures: real HTTP server + temp encrypted store (per file) ------
@pytest.fixture(scope="module")
def server_ctx(tmp_path_factory):
    base = tmp_path_factory.mktemp("p5-store")
    ctx = make_test_context()
    ctx.store = ClaimStore(base_dir=base)
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield ctx, srv.server_address[1]
    srv.shutdown()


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
def catalogue():
    return CGHSRateCatalogue.load()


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
                "source_page": it.get("page", 3),
            } for i, it in enumerate(items)],
        })
    return {"departments": depts}


def _proc(dept, desc, **kw):
    return (dept, [dict(desc=desc, **kw)])


# ===========================================================================
# 1 — catalogue preservation
# ===========================================================================
def test_all_2594_records_preserved(catalogue):
    payload = json.loads(CGHS_JSON.read_text(encoding="utf-8"))
    assert payload["scheme"] == "cghs"
    assert payload["record_count"] == 2594
    assert len(payload["records"]) == 2594
    assert "base_rate_column" not in payload
    assert "ward_multiplier_applied" not in payload
    assert payload["rate_source"] == "direct_master_ward_rates"
    assert tuple(payload["rate_columns"]) == RATE_COLUMNS

    # every record keeps code, description, all three ward raw rates,
    # speciality and workbook provenance — untouched
    for rec in payload["records"]:
        assert rec["code"] and rec["description"]
        for col in RATE_COLUMNS:
            assert f"{col}_raw" in rec and f"{col}_status" in rec
        assert rec["speciality"] and rec["tier"] and rec["facility"]
        assert rec["source_file"] and rec["source_rows"]

    assert len(catalogue) == 2594
    assert not hasattr(catalogue, "base_rate_column")
    assert catalogue.status["count"] == 2594
    assert "base_rate_column" not in catalogue.status
    r = catalogue.get("CN001")
    j = next(x for x in payload["records"] if x["code"] == "CN001")
    for col in RATE_COLUMNS:
        assert getattr(r, f"{col}_raw") == j[f"{col}_raw"]


# ===========================================================================
# 2/3/4 — matching tiers
# ===========================================================================
def test_exact_code_match(catalogue):
    """Exact CGHS code when reliably available retains source evidence."""
    ext = _synth(_proc("Non Invasive Procedure",
                       "SOME PROCEDURE ROW", code="CN001"))
    a = match_extraction(ext, catalogue)
    it = a["items"][0]
    assert it["match"]["method"] == "exact_code"
    assert it["match"]["status"] == "matched"
    assert it["match"]["candidates"][0]["code"] == "CN001"
    assert it["match"]["evidence"]["matched_field"] == "service_code"
    assert it["match"]["evidence"]["matched_value"] == "CN001"
    assert it["match"]["chosen_code"] is None   # never auto-chosen


def test_exact_description_match(catalogue):
    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    a = match_extraction(ext, catalogue)
    it = a["items"][0]
    assert it["match"]["method"] == "exact_description"
    assert it["match"]["status"] == "matched"
    assert it["match"]["candidates"][0]["code"] == "CC014"


def test_normalized_description_match(catalogue):
    """Case/punctuation noise still matches at the normalized tier."""
    ext = _synth(_proc("Non Invasive Procedure",
                       "ryles-tube   Insertion!!"))
    it = match_extraction(ext, catalogue)["items"][0]
    assert it["match"]["method"] == "normalized_description"
    assert it["match"]["status"] == "matched"
    assert it["match"]["candidates"][0]["code"] == "CC014"


def test_fuzzy_stays_candidate(catalogue):
    """Similarity suggestions are candidates for manual review ONLY —
    never silently accepted, never assigned a rate."""
    ext = _synth(_proc("Non Invasive Procedure",
                       "LUMBER PUNCTURE (1659088 )"))
    a = match_extraction(ext, catalogue)
    it = a["items"][0]
    assert it["match"]["method"] == "similarity"
    assert it["match"]["status"] == "candidate"
    assert it["match"]["chosen_code"] is None
    assert it["match"]["candidates"][0]["code"] == "NS064"
    assert it["match"]["candidates"][0]["similarity"] >= 0.72
    assert any("manual" in w for w in it["match"]["warnings"])
    # a candidate alone never yields a rate
    assert it["calculation"]["status"] == "mapping_required"
    assert it["calculation"]["reference_rates"] is None
    assert it["calculation"]["ward_rate"] is None
    assert a["stats"]["candidate_similarity"] == 1


def test_unmatched_gets_no_rate(catalogue):
    ext = _synth(_proc("Non Invasive Procedure",
                       "ZZZ SYNTHETIC PROCEDURE NOT IN CATALOGUE"))
    a = match_extraction(ext, catalogue)
    it = a["items"][0]
    assert it["match"]["status"] == "unmatched"
    assert it["match"]["candidates"] == []
    assert any("unmatched" in w for w in it["match"]["warnings"])
    assert it["calculation"]["status"] == "mapping_required"
    assert it["calculation"]["reference_rates"] is None
    assert it["calculation"]["ward_rate"] is None
    assert a["stats"]["unmatched"] == 1


def test_no_rate_without_mapping(catalogue):
    """Even an EXACT match assigns no rate until a human approves a
    mapping (no automatic rate approval, ever)."""
    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    it = match_extraction(ext, catalogue)["items"][0]
    assert it["match"]["status"] == "matched"
    assert it["mapping"] is None
    assert it["calculation"]["status"] == "mapping_required"
    assert it["calculation"]["reference_rates"] is None


def test_conflicting_matches_flagged(catalogue):
    """Code tier and description tier disagree -> ALL candidates kept,
    nothing chosen, conflict visibly flagged."""
    ext = _synth(_proc("Non Invasive Procedure", "Lumbar Puncture",
                       code="CN001"))   # CN001 != NS064 (Lumbar Puncture)
    it = match_extraction(ext, catalogue)["items"][0]
    assert it["match"]["status"] == "conflict"
    codes = {c["code"] for c in it["match"]["candidates"]}
    assert codes == {"CN001", "NS064"}
    assert it["match"]["chosen_code"] is None
    assert any("conflicting" in w for w in it["match"]["warnings"])
    assert it["calculation"]["status"] == "mapping_required"


def test_three_rate_columns_preserved(catalogue):
    """All three printed rate columns are carried verbatim on every
    candidate — never collapsed to one 'chosen' rate."""
    rec = catalogue.get("CC014")
    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    it = match_extraction(ext, catalogue)["items"][0]
    rates = it["match"]["candidates"][0]["rates"]
    assert set(rates) == set(RATE_COLUMNS)
    assert rates["rate_general"] == rec.rate_general_raw == "810.00"
    assert rates["rate_semi_private"] == rec.rate_semi_private_raw == "810.00"
    assert rates["rate_private"] == rec.rate_private_raw == "810.00"


# ===========================================================================
# 8/9/10 — direct ward master rates (NO multipliers) and review gating
# ===========================================================================
def _calc(ward, *, code="CN001", qty="2.00", billed="700.00",
          category="Procedure"):
    return calculate_procedure_rate(
        CGHSRateCatalogue.load().get(code),
        ward=ward, category=category, qty=qty, billed_amount=billed,
        approved_mapping=True)


def test_ward_master_rates_exact():
    """Direct master workbook rates for DP083 (17100/18000/18900),
    integer-paise exact, with NO multiplier."""
    g = _calc("general", code="DP083", billed="34200.00")
    assert g["status"] == "calculated"
    assert "ward_multiplier" not in g
    assert g["ward_rate_column"] == "rate_general"
    assert g["master_rate_raw"] == "17100.00"
    assert g["ward_rate"] == "17,100.00"
    assert g["calculated_amount"] == "34,200.00"
    assert g["difference"] == "0.00"

    s = _calc("semi", code="DP083", billed="34200.00")
    assert s["ward_rate_column"] == "rate_semi_private"
    assert s["ward_rate"] == "18,000.00"
    assert s["calculated_amount"] == "36,000.00"
    assert s["difference"] == "-1,800.00"

    p = _calc("private", code="DP083", billed="34200.00")
    assert p["ward_rate_column"] == "rate_private"
    assert p["ward_rate"] == "18,900.00"
    assert p["calculated_amount"] == "37,800.00"
    assert p["difference"] == "-3,600.00"

    assert WARD_RATE_COLUMNS == {k: WARD_TO_COLUMN[k]
                                 for k in ("general", "semi", "private")}
    assert set(WARD_RATE_COLUMNS) == {"general", "semi", "private"}
    import app.rates as rates
    assert not hasattr(rates, "BASE_RATE_COLUMN")


def test_non_procedure_never_rated():
    """Direct master rates are refused for every non-procedure category."""
    for category in ("Medicine", "Injection", "IP Pharmacy", "OP Pharmacy",
                     "OT Pharmacy", "Cathlab Consumable", "OT Consumable",
                     "Ward Consumable", "Investigation", "Consultation",
                     "Room Rent", "Other Service",
                     "Unclassified / Needs Review"):
        out = _calc("general", category=category)
        assert out["status"] == "not_applicable", category
        assert "ward_multiplier" not in out, category
        assert out["master_rate_raw"] is None, category
        assert out["ward_rate"] is None, category
        assert out["calculated_amount"] is None, category
        assert "only to identified procedures" in out["note"], category


def test_non_numeric_master_requires_review(catalogue):
    """Unlisted / malformed / GST master cells are never silently computed."""
    assert not hasattr(catalogue, "base_rate_column")
    assert "base_rate_column" not in catalogue.status
    assert "ward_multiplier_applied" not in catalogue.status

    for ward, code, status, raw in (
        ("general", "US003", "unlisted", "Unlisted.00"),
        ("general", "OG014", "malformed", "23512.5.00"),
    ):
        out = calculate_procedure_rate(
            catalogue.get(code), ward=ward, category="Procedure",
            qty="2.00", billed_amount="700.00", approved_mapping=True)
        assert out["status"] == "rate_review_required"
        assert out["master_rate_raw"] == raw
        assert out["master_rate_status"] == status
        assert out["ward_rate"] is None
        assert out["calculated_amount"] is None
        assert "manual review" in out["note"]
    # OG014's Semi-Private master cell IS plain numeric and calculates
    semi = _calc("semi", code="OG014", qty="1.00", billed="24750.00")
    assert semi["status"] == "calculated"
    assert semi["ward_rate"] == "24,750.00"
    assert semi["calculated_amount"] == "24,750.00"


def test_api_direct_master_rates(client, catalogue):
    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    status, d = client("/api/rates/match", {"extraction": ext,
                                            "ward": "general"})
    assert status == 200
    assert "base_rate_column" not in d
    assert d["production_enabled"] is True
    assert d["rate_source"] == "direct_master_ward_rates"
    assert d["rate_columns"] == list(RATE_COLUMNS)
    assert d["ward_rate_column"] == "rate_general"
    assert "ward_multiplier" not in d
    assert "no multipliers" in d["note"]
    it = d["items"][0]
    assert it["calculation"]["status"] == "mapping_required"
    assert it["calculation"]["ward_rate"] is None


def test_unknown_ward_rejected(client):
    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    status, d = client("/api/rates/match", {"extraction": ext,
                                            "ward": "deluxe"})
    assert status == 400
    assert "ward" in d["error"]


# ===========================================================================
# 11/12 — manual approval history + originals unchanged
# ===========================================================================
def test_approval_history_survives_reopen(client, catalogue):
    ext = _synth(_proc("Non Invasive Procedure",
                       "LUMBER PUNCTURE (1659088 )"),
                 _proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    status, d = client("/api/claims", {"scheme": "cghs", "title": "p5-hist",
                                       "patient": {}, "portal_raw": "",
                                       "extraction": ext})
    assert status == 201
    cid = d["claim_id"]

    status, a = client("/api/rates/match", {"extraction": ext,
                                            "ward": "private"})
    assert status == 200
    first = a["items"][0]
    assert first["match"]["status"] == "candidate"
    code = first["match"]["candidates"][0]["code"]

    status, r1 = client(f"/api/claims/cghs/{cid}/rates",
                        {"action": "approve", "item_ref": first["ref"],
                         "catalogue_code": code, "note": "spelling ok"})
    assert status == 200, r1
    entry = r1["rate_mappings"][0]
    assert entry["status"] == "approved"
    assert entry["catalogue_code"] == code
    assert [h["action"] for h in entry["history"]] == ["approve"]
    assert entry["history"][0]["at"] and entry["history"][0]["by"]

    # duplicate approval refused (history stays explicit)
    status, r2 = client(f"/api/claims/cghs/{cid}/rates",
                        {"action": "approve", "item_ref": first["ref"],
                         "catalogue_code": code})
    assert status == 409

    # reject the second item
    second = a["items"][1]
    status, r3 = client(f"/api/claims/cghs/{cid}/rates",
                        {"action": "reject", "item_ref": second["ref"],
                         "note": "not this code"})
    assert status == 200
    assert r3["rate_mappings"][1]["status"] == "rejected"

    # reopen the claim — both decisions and history intact
    cl = client.get(f"/api/claims/cghs/{cid}")
    assert len(cl["rate_mappings"]) == 2
    m0 = cl["rate_mappings"][0]
    assert m0["status"] == "approved" and m0["catalogue_code"] == code
    assert [h["action"] for h in m0["history"]] == ["approve"]
    assert cl["rate_mappings"][1]["status"] == "rejected"

    # re-save roundtrip — history preserved again
    status, rs = client("/api/claims", {
        "scheme": "cghs", "title": "p5-hist-2", "patient": {},
        "portal_raw": "", "extraction": cl["extraction"],
        "rate_mappings": cl["rate_mappings"]})
    assert status == 200 or status == 201, rs
    cl2 = client.get(f"/api/claims/cghs/{rs['claim_id']}")
    assert cl2["rate_mappings"] == cl["rate_mappings"]


def test_originals_unchanged(client, catalogue):
    """Rate matching/approval never rewrites original hospital values or
    portal-pasted text."""
    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    portal = "PORTAL PASTE 001"
    status, d = client("/api/claims", {"scheme": "cghs", "title": "p5-orig",
                                       "patient": {}, "portal_raw": portal,
                                       "extraction": ext})
    assert status == 201
    cid = d["claim_id"]
    orig_amount = ext["departments"][0]["items"][0]["amount"]
    orig_rate = ext["departments"][0]["items"][0]["unit_rate"]

    status, a = client("/api/rates/match", {"extraction": ext,
                                            "ward": "general"})
    it = a["items"][0]
    status, r = client(f"/api/claims/cghs/{cid}/rates",
                       {"action": "approve", "item_ref": it["ref"],
                        "catalogue_code": "CC014"})
    assert status == 200

    cl = client.get(f"/api/claims/cghs/{cid}")
    # hospital amounts + source rows untouched
    item = cl["extraction"]["departments"][0]["items"][0]
    assert item["amount"] == orig_amount
    assert item["unit_rate"] == orig_rate
    assert item["description_raw"] == "Ryles Tube Insertion"
    # portal text byte-exact
    assert cl["portal_paste"]["raw_text"] == portal
    # the approval added only its own record
    assert cl["rate_mappings"][0]["hospital_description"] == \
        "Ryles Tube Insertion"


# ===========================================================================
# 13 — CGHS / Railway isolation
# ===========================================================================
def test_cghs_railway_isolation(client):
    rw = RailwayRateCatalogue()
    assert len(rw) == 0
    assert rw.status["status"] == "pending_catalogue"
    assert rw.status["count"] == 0
    assert rw.status["columns"] == []

    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    # Railway match request: pending status, empty items, no CGHS columns
    status, d = client("/api/rates/match", {"scheme": "railway",
                                            "extraction": ext})
    assert status == 200
    assert d["scheme"] == "railway"
    assert d["status"] == "pending_catalogue"
    assert d["items"] == []
    assert d["rate_columns"] == []
    assert d["production_enabled"] is False
    assert "CGHS rates are used" in d["note"] or "no CGHS" in d["note"]
    # nothing anywhere in the Railway response resembles a CGHS code list
    assert "candidates" not in json.dumps(d)
    assert "CC014" not in json.dumps(d)

    # Railway claim refuses CGHS rate mappings entirely
    status, r = client("/api/claims",
                       {"scheme": "railway", "title": "rw-p5",
                        "patient": {}, "portal_raw": "",
                        "extraction": {"departments": []},
                        "rate_mappings": [{
                            "item_ref": {"dept_index": 0, "item_index": 0},
                            "hospital_description": "X",
                            "catalogue_code": "CC014",
                            "status": "approved",
                            "approved_at": "t", "approved_by": "user",
                            "history": []}]})
    assert status == 400
    assert "Railway" in r["error"] or "CGHS" in r["error"]

    # recording a mapping action on a Railway claim is refused (409)
    status, r2 = client("/api/claims", {"scheme": "railway",
                                        "title": "rw-p5b",
                                        "patient": {}, "portal_raw": "",
                                        "extraction": {"departments": []}})
    assert status == 201
    status, r3 = client(f"/api/claims/railway/{r2['claim_id']}/rates",
                        {"action": "approve",
                         "item_ref": {"dept_index": 0, "item_index": 0},
                         "catalogue_code": "CC014"})
    assert status == 409

    # CGHS matcher still works independently
    status, g = client("/api/rates/match", {"extraction": ext,
                                            "ward": "semi"})
    assert status == 200
    assert g["items"][0]["match"]["candidates"][0]["code"] == "CC014"


# ===========================================================================
# classification taxonomy (dept-first; keywords alone never a procedure)
# ===========================================================================
def test_classification_taxonomy():
    cases = [
        ("IP Pharmacy", "PARACETAMOL 500MG TABLET", "Medicine", False),
        ("IP Pharmacy", "CEFTRIAXONE 1G INJECTION", "Injection", False),
        ("IP Pharmacy", "AMLODIPINE TAB", "Medicine", False),
        ("IP Pharmacy", "SOME UNRECOGNISED ROW", "IP Pharmacy", False),
        ("OP Pharmacy", "PARACETAMOL 500MG TABLET", "Medicine", False),
        ("OT Pharmacy", "NORMAL SALINE 500ML", "OT Pharmacy", False),
        ("Cathlab Consumables", "GUIDE WIRE", "Cathlab Consumable", False),
        ("OT Consumables", "GAUZE PIECE", "OT Consumable", False),
        ("Ward Consumables", "IV CANNULA", "Ward Consumable", False),
        ("Investigation", "CBC", "Investigation", False),
        ("Investigation (Outsource)", "MRI BRAIN", "Investigation", False),
        ("Investigation Profile", "LIPID PROFILE", "Investigation", False),
        ("Consultation", "IP CONSULTATION", "Consultation", False),
        ("Room Rent", "GENERAL WARD", "Room Rent", False),
        ("Non Invasive Procedure", "RYLES TUBE", "Procedure", True),
        ("Blood Bank Procedure", "COMPONENT THERAPY", "Procedure", True),
        ("Equipment", "OXY SET", "Other Service", False),
        ("Hospital services (others)", "BED SIDE X RAY", "Other Service",
         False),
        ("Package charges", "PACKET X", "Other Service", False),
        ("Physiotherapy", "NEBULIZATION", "Other Service", False),
        ("Mystery dept", "ANYTHING", "Unclassified / Needs Review", True),
        ("", "LOOSE ROW", "Unclassified / Needs Review", True),
    ]
    for dept, desc, expect_cat, expect_review in cases:
        cls = classify_item({"department": dept, "section": "payer",
                             "item_name": desc, "description_raw": desc})
        assert cls["category"] == expect_cat, (dept, desc)
        assert cls["review"] is expect_review, (dept, desc)
        assert cls["department"] == dept          # preserved verbatim
        assert cls["payer_group"] == "payer"      # preserved verbatim

    # a strong procedure KEYWORD outside a procedure department is NOT a
    # procedure — keyword alone never establishes the category
    cls = classify_item({"department": "Hospital services (others)",
                         "section": "patient",
                         "item_name": "COMPLETE BRONCHOSCOPY",
                         "description_raw": "COMPLETE BRONCHOSCOPY"})
    assert cls["category"] == "Other Service"
    assert cls["review"] is False
    # ...and a procedure department row always stays a review candidate
    cls = classify_item({"department": "Non Invasive Procedure",
                         "section": "payer", "item_name": "X",
                         "description_raw": "X"})
    assert cls["category"] == "Procedure" and cls["review"] is True


def test_classification_drives_match_scope(catalogue):
    """Only procedure rows reach the matcher; pharmacy rows never get
    catalogue candidates or multiplier previews."""
    ext = _synth(
        _proc("Non Invasive Procedure", "Ryles Tube Insertion"),
        _proc("IP Pharmacy", "PARACETAMOL 500MG TABLET"),
        _proc("Consultation", "IP CONSULTATION"))
    a = match_extraction(ext, catalogue)
    assert a["stats"]["items_total"] == 3
    assert a["stats"]["procedures"] == 1
    assert len(a["items"]) == 1                     # only procedures listed
    assert a["items"][0]["match"]["candidates"][0]["code"] == "CC014"
    assert a["classification_stats"]["Medicine"]["total"] == 1
    assert a["classification_stats"]["Consultation"]["total"] == 1
    # non-procedure categories exist in the classification stats only
    assert "Injection" not in [i["classification"]["category"]
                               for i in a["items"]]


# ===========================================================================
# save-time validation (forged mappings refused loudly)
# ===========================================================================
def test_forged_mapping_rejected_at_save(client):
    ext = _synth(_proc("Non Invasive Procedure",
                       "LUMBER PUNCTURE (1659088 )"))
    status, d = client("/api/claims", {
        "scheme": "cghs", "title": "p5-forge", "patient": {},
        "portal_raw": "", "extraction": ext,
        "rate_mappings": [{
            "item_ref": {"dept_index": 0, "item_index": 0},
            "hospital_description": "LUMBER PUNCTURE (1659088 )",
            "catalogue_code": "CN001",     # NOT a candidate (fuzzy is NS064)
            "status": "approved", "approved_at": "t",
            "approved_by": "user", "history": []}]})
    assert status == 400
    assert "CN001" in d["error"] or "candidates" in d["error"]


def test_validate_rate_mappings_unit(catalogue):
    ext = _synth(_proc("Non Invasive Procedure",
                       "LUMBER PUNCTURE (1659088 )"))
    good = [{
        "item_ref": {"dept_index": 0, "item_index": 0},
        "hospital_description": "LUMBER PUNCTURE (1659088 )",
        "catalogue_code": "NS064", "status": "approved",
        "approved_at": "t", "approved_by": "user", "history": []}]
    out = validate_rate_mappings(ext, catalogue, good)
    assert out[0]["catalogue_code"] == "NS064"

    bad = [dict(good[0], catalogue_code="CN001")]
    with pytest.raises(ValueError, match="CN001"):
        validate_rate_mappings(ext, catalogue, bad)

    # mapping on a non-procedure row is refused
    ext2 = _synth(_proc("IP Pharmacy", "PARACETAMOL 500MG TABLET"))
    with pytest.raises(ValueError, match="procedure"):
        validate_rate_mappings(ext2, catalogue, [dict(
            good[0], item_ref={"dept_index": 0, "item_index": 0})])


def test_ward_invalid_rejected_engine():
    with pytest.raises(ValueError):
        match_extraction(_synth(_proc("Non Invasive Procedure", "X")),
                         CGHSRateCatalogue.load(), ward="deluxe")
