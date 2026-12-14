"""Phase 5 — CGHS rate matching and procedure-only ward calculation.

All synthetic edge cases; no patient data, no identifying information.
The 1,998-record catalogue is public CGHS reference data.

Mandated scenario coverage (Phase 5 brief §8):
  1  all 1,998 records preserved        -> test_all_1998_records_preserved
  2  exact CGHS code match              -> test_exact_code_match
  3  verified exact description match   -> test_exact_description_match
     normalized description match       -> test_normalized_description_match
  4  fuzzy stays a candidate            -> test_fuzzy_stays_candidate
  5  unmatched procedure gets no rate   -> test_unmatched_gets_no_rate
     no rate without approved mapping   -> test_no_rate_without_mapping
  6  conflicting matches flagged        -> test_conflicting_matches_flagged
  7  all three rate columns preserved   -> test_three_rate_columns_preserved
  8  x1.10 / x1.00 / x1.15 ward math    -> test_ward_multipliers_exact
  9  non-procedures never multiplied    -> test_non_procedure_never_multiplied
 10  unconfirmed column blocks prod     -> test_unconfirmed_column_blocks_production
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

from app.catalogue import (CGHSRateCatalogue, RATE_COLUMNS,
                           RailwayRateCatalogue)
from app.rates import (BASE_RATE_COLUMN, WARD_MULTIPLIERS,
                       calculate_procedure_rate, classify_item,
                       match_extraction, validate_rate_mappings)
from app.server import AppContext, create_server
from app.storage import ClaimStore

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
CGHS_JSON = REPO_ROOT / "data" / "catalogue" / "cghs_rates.json"


# --- test fixtures: real HTTP server + temp encrypted store (per file) ------
@pytest.fixture(scope="module")
def server_ctx(tmp_path_factory):
    base = tmp_path_factory.mktemp("p5-store")
    ctx = AppContext()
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
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def _get(path, timeout=60):
        with urllib.request.urlopen(base + path, timeout=timeout) as r:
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
def test_all_1998_records_preserved(catalogue):
    payload = json.loads(CGHS_JSON.read_text(encoding="utf-8"))
    assert payload["scheme"] == "cghs"
    assert payload["record_count"] == 1998
    assert len(payload["records"]) == 1998
    assert payload["base_rate_column"] is None
    assert payload["ward_multiplier_applied"] is False
    assert tuple(payload["rate_columns"]) == RATE_COLUMNS

    # every record keeps code, description, all three raw rates,
    # speciality and provenance — untouched
    for rec in payload["records"]:
        assert rec["code"] and rec["description"]
        for col in ("rate_non_nabh", "rate_nabh", "rate_super_speciality"):
            assert f"{col}_raw" in rec
        assert rec["speciality"]
        assert rec["source_file"] and rec["source_page"]

    assert len(catalogue) == 1998
    assert catalogue.base_rate_column is None
    assert catalogue.status["count"] == 1998
    assert catalogue.status["base_rate_column"] is None
    # catalogue object serves the SAME raw values as the file
    r = catalogue.get("CN001")
    j = next(x for x in payload["records"] if x["code"] == "CN001")
    assert r.rate_non_nabh_raw == j["rate_non_nabh_raw"]
    assert r.rate_nabh_raw == j["rate_nabh_raw"]
    assert r.rate_super_speciality_raw == j["rate_super_speciality_raw"]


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
    assert it["calculation"]["ward_adjusted_rate"] is None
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
    assert it["calculation"]["ward_adjusted_rate"] is None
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
    assert set(rates) == {"rate_non_nabh", "rate_nabh",
                          "rate_super_speciality"}
    assert rates["rate_non_nabh"] == rec.rate_non_nabh_raw == "689"
    assert rates["rate_nabh"] == rec.rate_nabh_raw == "810"
    assert rates["rate_super_speciality"] == rec.rate_super_speciality_raw \
        == "810"


# ===========================================================================
# 8/9/10 — ward multipliers (procedure-only) and production gating
# ===========================================================================
def _calc(ward, *, column="rate_non_nabh", qty="2.00", billed="700.00",
          category="Procedure"):
    return calculate_procedure_rate(
        CGHSRateCatalogue.load().get("CN001"),  # 350/350/350
        ward=ward, category=category, qty=qty, billed_amount=billed,
        approved_mapping=True, base_rate_column=column)


def test_ward_multipliers_exact():
    """General x1.10 / Semi-Private x1.00 / Private x1.15 on the selected
    procedure base rate, integer-paise exact."""
    g = _calc("general")
    assert g["status"] == "calculated"
    assert g["ward_multiplier"] == "1.10"
    assert g["base_rate"] == "350.00"
    assert g["ward_adjusted_rate"] == "385.00"
    assert g["calculated_amount"] == "770.00"      # 385.00 x 2
    assert g["difference"] == "-70.00"             # 700.00 billed - 770.00

    s = _calc("semi")
    assert s["ward_multiplier"] == "1.00"
    assert s["ward_adjusted_rate"] == "350.00"
    assert s["calculated_amount"] == "700.00"
    assert s["difference"] == "0.00"

    p = _calc("private")
    assert p["ward_multiplier"] == "1.15"
    assert p["ward_adjusted_rate"] == "402.50"
    assert p["calculated_amount"] == "805.00"      # 402.50 x 2
    assert p["difference"] == "-105.00"            # 700.00 - 805.00

    assert set(WARD_MULTIPLIERS) == {"general", "semi", "private"}
    assert str(WARD_MULTIPLIERS["general"]) == "1.10"
    assert str(WARD_MULTIPLIERS["semi"]) == "1.00"
    assert str(WARD_MULTIPLIERS["private"]) == "1.15"


def test_non_procedure_never_multiplied():
    """Ward multipliers are refused for every non-procedure category —
    even with an approved mapping and a confirmed column."""
    for category in ("Medicine", "Injection", "IP Pharmacy", "OP Pharmacy",
                     "OT Pharmacy", "Cathlab Consumable", "OT Consumable",
                     "Ward Consumable", "Investigation", "Consultation",
                     "Room Rent", "Other Service",
                     "Unclassified / Needs Review"):
        out = _calc("general", category=category)
        assert out["status"] == "not_applicable", category
        assert out["ward_multiplier"] is None, category
        assert out["ward_adjusted_rate"] is None, category
        assert out["calculated_amount"] is None, category
        assert "only to identified procedures" in out["note"], category
    # and the engine default refuses even the procedure category when the
    # column is unconfirmed (covered next) — no silent fallback multiplier


def test_unconfirmed_column_blocks_production(catalogue):
    """base_rate_column is None in the catalogue, module and API:
    production calculation stays disabled everywhere."""
    assert BASE_RATE_COLUMN is None
    assert catalogue.base_rate_column is None
    assert catalogue.status["base_rate_column"] is None
    assert catalogue.status["ward_multiplier_applied"] is False

    # engine default (no explicit column): pending, three reference rates,
    # NO computed value
    out = calculate_procedure_rate(
        catalogue.get("CN001"), ward="general", category="Procedure",
        qty="2.00", billed_amount="700.00", approved_mapping=True)
    assert out["status"] == "pending_confirmation"
    assert out["base_rate_column"] is None
    assert out["base_rate"] is None
    assert out["ward_adjusted_rate"] is None
    assert out["calculated_amount"] is None
    assert out["reference_rates"] == {
        "rate_non_nabh": "350", "rate_nabh": "350",
        "rate_super_speciality": "350"}
    assert "pending" in out["note"]
    # (the same disabled state is asserted over HTTP in
    #  test_api_production_disabled below)


def test_api_production_disabled(client, catalogue):
    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    status, d = client("/api/rates/match", {"extraction": ext,
                                            "ward": "general"})
    assert status == 200
    assert d["base_rate_column"] is None
    assert d["production_enabled"] is False
    assert d["rate_columns"] == ["rate_non_nabh", "rate_nabh",
                                 "rate_super_speciality"]
    assert d["ward_multiplier"] == "1.10"
    assert "pending" in d["note"].lower() or "confirmed" in d["note"].lower()
    it = d["items"][0]
    assert it["calculation"]["status"] == "mapping_required"
    assert it["calculation"]["ward_adjusted_rate"] is None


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
