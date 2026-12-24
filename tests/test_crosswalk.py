"""Phase 6 — CGHS hospital-to-catalogue procedure crosswalk.

Synthetic cases only where actual bills do not provide a scenario —
clearly labelled. No patient data. The 2,594-record master catalogue is from three ward workbooks.
CGHS master workbook reference data.

Mandated scenario coverage (Phase 6 brief §9):
  1  exact hospital-to-CGHS lookup   -> test_exact_crosswalk_lookup
  2  manually approved mapping       -> test_manual_approval_full_record
  3  rejected candidate              -> test_rejected_candidate
  4  unmapped item has no rate       -> test_unmapped_item_has_no_rate
  5  invalid CGHS code rejection     -> test_invalid_code_rejected
  6  conflicting mapping detection   -> test_conflicting_mappings_flagged
  7  multiple candidates -> review   -> test_multiple_candidates_require_review
  8  duplicate crosswalk import      -> test_duplicate_import_detected
  9  CSV preview and validation      -> test_csv_preview_and_validation
 10  history through save and reopen -> test_history_survives_revise_reopen
 11  encrypted crosswalk storage     -> test_encrypted_crosswalk_storage
 12  original hospital amounts kept  -> test_original_amounts_unchanged
 13  CGHS/Railway isolation          -> test_cghs_railway_isolation
 14  direct ward master rates        -> test_direct_master_rates_after_approval
+   search/CSV/export unit coverage, template parses, no auto-approval.
"""
from __future__ import annotations

import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.catalogue import CGHSRateCatalogue, RATE_COLUMNS, WARD_TO_COLUMN, RailwayRateCatalogue
from app.rates import (WARD_RATE_COLUMNS,
                       apply_import_rows, build_import_preview,
                       export_mappings_csv, parse_crosswalk_csv,
                       search_catalogue)
from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
TEMPLATE = REPO_ROOT / "app" / "static" / "crosswalk_template.csv"


# --- fixtures: real HTTP server + temp encrypted store ----------------------
@pytest.fixture(scope="module")
def server_ctx(tmp_path_factory):
    base = tmp_path_factory.mktemp("p6-store")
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
                "source_page": it.get("page", 5),
            } for i, it in enumerate(items)],
        })
    return {"source": {"source_file": "SYNTHETIC_P6_BILL.pdf"},
            "departments": depts}


def _proc(dept, desc, **kw):
    return (dept, [dict(desc=desc, **kw)])


def _save(client, ext, title="p6", **extra):
    payload = {"scheme": "cghs", "title": title, "patient": {},
               "portal_raw": "", "extraction": ext}
    payload.update(extra)
    status, d = client("/api/claims", payload)
    assert status == 201, d
    return d["claim_id"]


def _analysis(client, ext, **extra):
    payload = {"extraction": ext, "ward": "semi"}
    payload.update(extra)
    status, d = client("/api/rates/match", payload)
    assert status == 200, d
    return d


# ===========================================================================
# 1 — exact hospital-to-CGHS lookup (search + exact match tier)
# ===========================================================================
def test_exact_crosswalk_lookup(client, catalogue):
    # catalogue search: exact code and exact description both resolve
    status, d = client("/api/crosswalk/search", {"query": "CC014"})
    assert status == 200
    assert d["total"] >= 1
    top = d["records"][0]
    assert top["code"] == "CC014"
    assert top["description"] == "Ryles Tube Insertion"
    assert set(top["rates"]) == set(RATE_COLUMNS)
    assert d["specialities"] and d["total"] <= 2594

    status, d2 = client("/api/crosswalk/search",
                        {"query": "Ryles Tube Insertion"})
    assert status == 200
    assert d2["records"][0]["code"] == "CC014"

    # the same hospital row also resolves through the match engine's
    # exact-description tier (the deterministic lookup)
    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    a = _analysis(client, ext)
    assert a["items"][0]["match"]["method"] == "exact_description"
    assert a["items"][0]["match"]["candidates"][0]["code"] == "CC014"


def test_search_unit(catalogue):
    """search_catalogue is deterministic, bounded and rate-preserving."""
    r1 = search_catalogue(catalogue, "CC014")
    assert r1["records"][0]["code"] == "CC014"
    r2 = search_catalogue(catalogue, "", limit=5)
    assert len(r2["records"]) == 5 and r2["total"] == 2594
    r3 = search_catalogue(catalogue, "zzz-no-such-record")
    assert r3["total"] == 0 and r3["records"] == []
    spec = r3["specialities"][0]
    r4 = search_catalogue(catalogue, "", speciality=spec, limit=100)
    assert r4["total"] > 0
    assert all(x["speciality"] == spec for x in r4["records"])
    # searching never mutates the catalogue
    assert len(catalogue) == 2594


# ===========================================================================
# 2 — manual approval produces the complete crosswalk record
# ===========================================================================
def test_manual_approval_full_record(client):
    ext = _synth(
        _proc("Non Invasive Procedure",
              "SOME LOCAL PROCEDURE XYZ", code="46221", amount="500.00"),
        _proc("IP Pharmacy", "PARACETAMOL 500MG TABLET"))
    cid = _save(client, ext, "p6-approve")
    a = _analysis(client, ext)
    it = a["items"][0]
    assert it["match"]["status"] == "unmatched"     # synthetic: no candidate
    status, d = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": it["ref"], "catalogue_code": "CN001",
        "via": "crosswalk",
        "note": "procedure room charge maps to catalogue consultation row"})
    assert status == 200, d
    e = d["rate_mappings"][0]
    # every field the Phase 6 crosswalk model requires
    assert e["mapping_id"].startswith("m-")
    assert e["item_ref"]["dept_index"] == 0 and e["item_ref"]["item_index"] == 0
    assert e["item_ref"]["department"] == "Non Invasive Procedure"
    assert e["item_ref"]["section"] == "payer"
    assert e["hospital_description"] == "SOME LOCAL PROCEDURE XYZ"
    assert e["hospital_code"] == "46221"
    assert e["department"] == "Non Invasive Procedure"
    assert e["payer_group"] == "payer"
    assert e["bill_reference"]["claim_id"] == cid
    assert e["bill_reference"]["source_file"] == "SYNTHETIC_P6_BILL.pdf"
    assert e["catalogue_code"] == "CN001"
    assert e["catalogue_description"] == "Consultation OPD"
    assert e["catalogue_rates"] == {"rate_general": "350.00",
                                    "rate_semi_private": "350.00",
                                    "rate_private": "350.00"}
    assert e["catalogue_speciality"]
    assert e["method"] == "crosswalk_manual"
    assert e["evidence"]["via"] == "crosswalk"
    assert e["evidence"]["selected_from"] == "catalogue_search"
    assert "procedure room charge" in e["reason"]
    assert e["status"] == "approved"
    assert e["approved_at"] and e["decided_at"] and e["approved_by"] == "user"
    assert e["version"] == 1
    assert [h["action"] for h in e["history"]] == ["approve"]
    # hospital description kept verbatim, independent of the catalogue one
    assert e["hospital_description"] != e["catalogue_description"]
    # approval requires a reason (crosswalk via) — checked before anything
    status, d0 = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": it["ref"],
        "catalogue_code": "NM009", "via": "crosswalk"})
    assert status == 400 and "reason" in d0["error"]


# ===========================================================================
# 3 / 4 — rejection and unmapped items
# ===========================================================================
def test_rejected_candidate(client):
    ext = _synth(_proc("Non Invasive Procedure",
                       "LUMBER PUNCTURE (1659088 )"))
    cid = _save(client, ext, "p6-reject")
    a = _analysis(client, ext)
    it = a["items"][0]
    assert it["match"]["status"] == "candidate"
    status, d = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "reject", "item_ref": it["ref"],
        "note": "different procedure despite similar name"})
    assert status == 200, d
    e = d["rate_mappings"][0]
    assert e["status"] == "rejected"
    assert e["decided_at"] and e["approved_by"] == "user"
    assert e["version"] == 1
    assert [h["action"] for h in e["history"]] == ["reject"]
    # rejected item carries no catalogue rates of its own
    assert e["catalogue_rates"] is None
    # rejection never yields a rate
    a2 = _analysis(client, ext, rate_mappings=d["rate_mappings"])
    assert a2["coverage"]["rejected"] == 1
    assert a2["coverage"]["approved"] == 0
    assert a2["items"][0]["calculation"]["status"] in (
        "mapping_required", "not_applicable")


def test_unmapped_item_has_no_rate(client):
    ext = _synth(_proc("Non Invasive Procedure",
                       "ZZZ NEVER MATCHED PROCEDURE"))
    a = _analysis(client, ext)
    it = a["items"][0]
    assert it["mapping"] is None
    assert it["match"]["status"] == "unmatched"
    assert it["calculation"]["status"] == "mapping_required"
    assert it["calculation"]["reference_rates"] is None
    assert it["calculation"]["ward_rate"] is None
    assert a["coverage"]["unmapped"] == 1
    assert a["coverage"]["approved"] == 0


# ===========================================================================
# 5 — invalid CGHS codes rejected (API + import)
# ===========================================================================
def test_invalid_code_rejected(client, catalogue):
    ext = _synth(_proc("Non Invasive Procedure",
                       "LUMBER PUNCTURE (1659088 )"))
    cid = _save(client, ext, "p6-badcode")
    a = _analysis(client, ext)
    it = a["items"][0]
    # not among the item's candidates (Phase 5 gate kept)
    status, d = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": it["ref"],
        "catalogue_code": "CN001", "note": "x"})
    assert status == 409 and "candidates" in d["error"]
    # crosswalk via still refuses codes outside the real catalogue
    status, d = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": it["ref"],
        "catalogue_code": "ZZ999", "via": "crosswalk", "note": "x"})
    assert status == 400 and "unknown catalogue code" in d["error"]
    # import validates against the catalogue too
    csv = ("hospital_description,hospital_code,department,payer_group,"
           "bill_reference,catalogue_code,reason\n"
           '"LUMBER PUNCTURE (1659088 )",,Non Invasive Procedure,payer,'
           'B1,ZZ999,"bad code"\n')
    status, p = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "bad.csv"})
    assert status == 200
    assert p["preview"]["summary"]["invalid"] == 1
    assert "ZZ999" in p["preview"]["rows"][0]["issues"][0]
    status, c = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "bad.csv", "commit": True})
    assert status == 200 and c["applied"] == 0
    assert len(c["rate_mappings"]) == 0
    # the master catalogue still holds 2,594 records (nothing added)
    assert len(catalogue) == 2594


# ===========================================================================
# 6 — conflicting mappings flagged (shared code + import conflicts)
# ===========================================================================
def test_conflicting_mappings_flagged(client):
    ext = _synth(
        _proc("Non Invasive Procedure", "LUMBER PUNCTURE (1659088 )"),
        _proc("Blood Bank Procedure", "COMPONENT THERAPY ROW"))
    cid = _save(client, ext, "p6-conflict")
    a = _analysis(client, ext)
    # both items explicitly approved to the SAME catalogue code
    for it in a["items"]:
        status, d = client(f"/api/claims/cghs/{cid}/rates", {
            "action": "approve", "item_ref": it["ref"],
            "catalogue_code": "NS064", "via": "crosswalk",
            "note": "reviewed: both billed rows are the same procedure"})
        assert status == 200, d
    a2 = _analysis(client, ext, rate_mappings=d["rate_mappings"])
    assert a2["coverage"]["approved"] == 2
    assert a2["coverage"]["conflicting"] == 2          # shared-code review
    assert all("shared_code" in it["flags"] for it in a2["items"])
    # each source identity preserved independently (full records)
    descs = {m["hospital_description"] for m in d["rate_mappings"]}
    assert descs == {"LUMBER PUNCTURE (1659088 )", "COMPONENT THERAPY ROW"}
    ids = {m["mapping_id"] for m in d["rate_mappings"]}
    assert len(ids) == 2
    assert all(m["bill_reference"]["claim_id"] == cid
               for m in d["rate_mappings"])

    # import-side conflict: an APPROVED mapping is never overwritten
    csv = ("hospital_description,hospital_code,department,payer_group,"
           "bill_reference,catalogue_code,reason\n"
           '"LUMBER PUNCTURE (1659088 )",,Non Invasive Procedure,payer,'
           'B1,CC014,"try to overwrite approved NS064"\n')
    status, p = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "conflict.csv"})
    assert p["preview"]["rows"][0]["status"] == "conflict"
    assert any("APPROVED" in x for x in p["preview"]["rows"][0]["issues"])
    status, c = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "conflict.csv",
                        "commit": True})
    assert c["applied"] == 0
    approved = [m for m in c["rate_mappings"]
                if m["status"] == "approved"]
    assert approved[0]["catalogue_code"] == "NS064"    # unchanged


def test_conflicting_tiers_flagged_multi(client):
    """Code tier and description tier disagree -> multiple candidates,
    explicit review, nothing chosen."""
    ext = _synth(_proc("Non Invasive Procedure", "Lumbar Puncture",
                       code="CN001"))
    a = _analysis(client, ext)
    it = a["items"][0]
    assert it["match"]["status"] == "conflict"
    assert len(it["match"]["candidates"]) == 2
    assert it["match"]["chosen_code"] is None
    assert "match_conflict" in it["flags"]
    assert a["coverage"]["pending_review"] == 1
    assert a["coverage"]["approved"] == 0


# ===========================================================================
# 7 — multiple candidates require review (similarity top list, never chosen)
# ===========================================================================
def test_multiple_candidates_require_review(client):
    # synthetic: two catalogue candidates reach the similarity tier for
    # one hospital row — both preserved, none approved
    ext = _synth(_proc("Non Invasive Procedure", "Lumbar Puncture",
                       code="CN001"))
    a = _analysis(client, ext)
    it = a["items"][0]
    assert len(it["match"]["candidates"]) >= 2
    assert it["mapping"] is None
    assert it["calculation"]["status"] == "mapping_required"
    # and a plain similarity case keeps the suggestion label explicit
    ext2 = _synth(_proc("Non Invasive Procedure",
                        "TRACHEOSTOMY CHANGE"))
    a2 = _analysis(client, ext2)
    it2 = a2["items"][0]
    assert it2["match"]["status"] == "candidate"
    assert any("never auto-applied" in w for w in it2["match"]["warnings"])


# ===========================================================================
# 8 / 9 — CSV preview, validation, duplicates, pending-only commit
# ===========================================================================
def _csv(rows) -> str:
    header = ("hospital_description,hospital_code,department,payer_group,"
              "bill_reference,catalogue_code,reason\n")
    return header + "".join(rows)


def test_csv_preview_and_validation(client):
    ext = _synth(
        _proc("Non Invasive Procedure", "LUMBER PUNCTURE (1659088 )",
              code="3012400"),
        _proc("Non Invasive Procedure", "SOME LOCAL PROCEDURE XYZ"))
    cid = _save(client, ext, "p6-csv")
    csv = _csv([
        '"LUMBER PUNCTURE (1659088 )",3012400,Non Invasive Procedure,'
        'payer,B1,NS064,"spelling confirmed"\n',
        '"LUMBER PUNCTURE (1659088 )",3012400,Non Invasive Procedure,'
        'payer,B1,CC014,"conflicting second row for same item"\n',
        '"SOME LOCAL PROCEDURE XYZ",,Non Invasive Procedure,payer,B1,'
        'CN001,"local procedure mapped"\n',
        '"GHOST ROW NOT IN EXTRACTION",,Non Invasive Procedure,payer,B1,'
        'CN001,"unknown item"\n',
        '"SOME LOCAL PROCEDURE XYZ",,Non Invasive Procedure,payer,B1,'
        'ZZ999,"bad code"\n',
    ])
    # preview stores NOTHING
    status, p = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "review_batch.csv"})
    assert status == 200 and p["commit"] is False
    s = p["preview"]["summary"]
    assert s["total"] == 5 and s["ok"] == 2
    assert s["conflict"] == 1 and s["invalid"] == 2
    assert p["preview"]["source"] == "review_batch.csv"
    assert p["preview"]["at"]
    cl = client.get(f"/api/claims/cghs/{cid}")
    assert cl["rate_mappings"] == []                  # nothing stored yet

    # commit stores ONLY the valid rows, always as pending
    status, c = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "review_batch.csv",
                        "commit": True})
    assert status == 200 and c["applied"] == 2 and c["skipped"] == 3
    assert c["production_enabled"] is True
    assert all(m["status"] == "pending" for m in c["rate_mappings"])
    assert not any(m["status"] == "approved" for m in c["rate_mappings"])
    # provenance preserved at batch and row level
    assert c["crosswalk_imports"][0]["source"] == "review_batch.csv"
    assert c["crosswalk_imports"][0]["at"]
    row_entry = next(m for m in c["rate_mappings"]
                     if m["catalogue_code"] == "NS064")
    assert row_entry["import"]["source"] == "review_batch.csv"
    assert row_entry["import"]["csv_row"] == 2
    assert row_entry["method"] == "crosswalk_import"
    assert row_entry["history"][0]["action"] == "import"
    # pending import never yields a rate
    a = _analysis(client, ext, rate_mappings=c["rate_mappings"])
    assert a["coverage"]["pending_import"] == 2
    assert a["coverage"]["approved"] == 0
    assert all(i["calculation"]["status"] == "mapping_required"
               for i in a["items"])


def test_duplicate_import_detected(client):
    ext = _synth(_proc("Non Invasive Procedure",
                       "LUMBER PUNCTURE (1659088 )"))
    cid = _save(client, ext, "p6-dup")
    csv = _csv(['"LUMBER PUNCTURE (1659088 )",,Non Invasive Procedure,'
                'payer,B1,NS064,"first import"\n',
                '"LUMBER PUNCTURE (1659088 )",,Non Invasive Procedure,'
                'payer,B1,NS064,"exact duplicate row"\n'])
    status, c1 = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                        {"csv_text": csv, "source": "dup.csv",
                         "commit": True})
    assert c1["applied"] == 1 and c1["skipped"] == 1
    assert len(c1["rate_mappings"]) == 1
    # importing the identical file again: duplicate detected, no doubles
    status, c2 = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                        {"csv_text": csv, "source": "dup.csv",
                         "commit": True})
    assert c2["applied"] == 0 and c2["skipped"] == 2
    assert len(c2["rate_mappings"]) == 1
    dup_rows = [r for r in c2["preview"]["rows"]
                if r["status"] == "duplicate"]
    assert len(dup_rows) == 2
    assert all(r["action"] == "will_skip" for r in dup_rows)
    assert any("duplicate" in x or "pending mapping" in x
               for x in dup_rows[0]["issues"] + dup_rows[1]["issues"])


def test_csv_template_parses():
    """The shipped template parses cleanly and is harmless by design
    (its EXAMPLE row resolves to no real item)."""
    text = TEMPLATE.read_text(encoding="utf-8")
    rows = parse_crosswalk_csv(text)
    assert len(rows) == 1
    assert set(rows[0]) >= {"hospital_description", "catalogue_code",
                            "reason", "row_no"}
    # malformed headers refused loudly
    with pytest.raises(ValueError, match="missing required column"):
        parse_crosswalk_csv("foo,bar\n1,2\n")
    with pytest.raises(ValueError, match="empty"):
        parse_crosswalk_csv("   ")


def test_apply_import_rows_unit(catalogue):
    """apply_import_rows only writes will_create/will_update rows and
    always as pending."""
    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    rows = parse_crosswalk_csv(_csv(
        ['"Ryles Tube Insertion",,Non Invasive Procedure,payer,B1,'
         'CC014,"unit test"\n']))
    preview = build_import_preview(rows, ext, catalogue, [],
                                   source="unit.csv", now="2026-12-11T00:00:00Z")
    assert preview["rows"][0]["action"] == "will_create"
    mappings = []
    res = apply_import_rows(preview, mappings, source="unit.csv",
                            now="2026-12-11T00:00:00Z")
    assert res == {"applied": 1, "skipped": 0}
    assert mappings[0]["status"] == "pending"
    assert mappings[0]["catalogue_rates"] == {
        "rate_general": "810.00", "rate_semi_private": "810.00",
        "rate_private": "810.00"}


def test_export_csv_unit():
    mappings = [{
        "mapping_id": "m-001", "hospital_description": "HOSP DESC",
        "hospital_code": "46221", "department": "Non Invasive Procedure",
        "payer_group": "payer", "bill_reference": "B1",
        "catalogue_code": "CC014", "catalogue_description": "Ryles Tube "
        "Insertion",
        "catalogue_rates": {"rate_general": "810.00",
                            "rate_semi_private": "810.00",
                            "rate_private": "810.00"},
        "catalogue_speciality": "Critical Care Procedure",
        "method": "crosswalk_manual", "status": "approved", "version": 1,
        "reason": "reviewed", "decided_at": "2026-12-11T00:00:00Z",
        "history": [{"action": "approve"}],
    }, {"mapping_id": "m-002", "status": "pending",
        "hospital_description": "X", "item_ref": {}}]
    csv, n = export_mappings_csv(mappings, "approved")
    assert n == 1
    lines = csv.strip().splitlines()
    assert lines[0].startswith("mapping_id,hospital_description")
    assert "CC014" in lines[1] and "pending" not in lines[1]
    assert "810.00" in lines[1]
    csv_all, n_all = export_mappings_csv(mappings, "all")
    assert n_all == 2


# ===========================================================================
# 10 — approval/rejection history through save, reopen and revise
# ===========================================================================
def test_history_survives_revise_reopen(client):
    ext = _synth(_proc("Non Invasive Procedure",
                       "LUMBER PUNCTURE (1659088 )"))
    cid = _save(client, ext, "p6-hist")
    a = _analysis(client, ext)
    it = a["items"][0]
    code = it["match"]["candidates"][0]["code"]        # NS064
    status, r1 = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": it["ref"], "catalogue_code": code,
        "via": "crosswalk", "note": "first review"})
    assert status == 200
    assert r1["rate_mappings"][0]["version"] == 1

    # revise to a different catalogue code — explicit, versioned
    status, r2 = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": it["ref"], "catalogue_code": "CC014",
        "via": "crosswalk", "note": "second review: different procedure"})
    assert status == 200
    e = r2["rate_mappings"][0]
    assert e["version"] == 2
    assert [h["action"] for h in e["history"]] == ["approve", "revise"]
    assert e["history"][1]["previous_code"] == code
    assert e["catalogue_code"] == "CC014"
    # same code again -> no-op refused (history stays meaningful)
    status, r3 = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": it["ref"], "catalogue_code": "CC014",
        "via": "crosswalk", "note": "repeat"})
    assert status == 409

    # reopen: full history intact
    cl = client.get(f"/api/claims/cghs/{cid}")
    e = cl["rate_mappings"][0]
    assert e["version"] == 2 and e["status"] == "approved"
    assert [h["action"] for h in e["history"]] == ["approve", "revise"]

    # re-save roundtrip: mappings + import log both survive
    status, rs = client("/api/claims", {
        "scheme": "cghs", "title": "p6-hist-2", "patient": {},
        "portal_raw": "", "extraction": cl["extraction"],
        "rate_mappings": cl["rate_mappings"],
        "crosswalk_imports": cl["crosswalk_imports"]})
    assert status == 201, rs
    cl2 = client.get(f"/api/claims/cghs/{rs['claim_id']}")
    assert cl2["rate_mappings"] == cl["rate_mappings"]
    assert cl2["crosswalk_imports"] == cl["crosswalk_imports"]


# ===========================================================================
# 11 — encrypted crosswalk storage
# ===========================================================================
def test_encrypted_crosswalk_storage(client, server_ctx):
    ctx = server_ctx[0]
    ext = _synth(_proc("Non Invasive Procedure",
                       "LUMBER PUNCTURE (1659088 )"))
    csv = _csv(['"LUMBER PUNCTURE (1659088 )",,Non Invasive Procedure,'
                'payer,B1,NS064,"stored encrypted"\n'])
    cid = _save(client, ext, "p6-enc")
    status, c = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "enc.csv",
                        "commit": True})
    assert c["applied"] == 1
    path = ctx.store.base_dir / "cghs" / f"{cid}.json"
    raw = path.read_bytes()
    envelope = json.loads(raw)
    assert envelope["__gcs_enc"] in (True, 1)
    assert envelope["alg"] and envelope["ct"]
    # no crosswalk or hospital plaintext anywhere in the file
    assert b"LUMBER" not in raw
    assert b"NS064" not in raw
    assert b"crosswalk_import" not in raw
    # but the claim loads back with the mapping intact
    cl = client.get(f"/api/claims/cghs/{cid}")
    assert cl["rate_mappings"][0]["catalogue_code"] == "NS064"


# ===========================================================================
# 12 — original hospital amounts never change
# ===========================================================================
def test_original_amounts_unchanged(client):
    ext = _synth(_proc("Non Invasive Procedure",
                       "LUMBER PUNCTURE (1659088 )",
                       amount="3000.00", rate="3000.00"),
                 _proc("IP Pharmacy", "PARACETAMOL 500MG TABLET",
                       amount="50.00", rate="5.00", qty="10.00"))
    orig = json.loads(json.dumps(ext))
    cid = _save(client, ext, "p6-orig")
    a = _analysis(client, ext)
    it = a["items"][0]
    csv = _csv(['"LUMBER PUNCTURE (1659088 )",,Non Invasive Procedure,'
                'payer,B1,NS064,"amount not used as evidence"\n'])
    status, c = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "orig.csv",
                        "commit": True})
    status, d = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": it["ref"], "catalogue_code": "NS064",
        "via": "crosswalk", "note": "reviewed"})
    assert status == 200
    cl = client.get(f"/api/claims/cghs/{cid}")
    assert cl["extraction"] == orig                   # byte-for-byte JSON
    # hospital amounts identical to the source extraction
    got = cl["extraction"]["departments"][0]["items"][0]
    assert got["amount"] == "3000.00" and got["unit_rate"] == "3000.00"
    # approval stores catalogue rates SEPARATELY — hospital values not
    # touched, no amount rewritten anywhere
    e = cl["rate_mappings"][0]
    assert e["catalogue_rates"]["rate_general"] == "2700.00"
    assert got["amount"] != e["catalogue_rates"]["rate_general"]


# ===========================================================================
# 13 — CGHS / Railway isolation
# ===========================================================================
def test_cghs_railway_isolation(client):
    rw = RailwayRateCatalogue()
    assert len(rw) == 0 and rw.status["status"] == "pending_catalogue"

    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion"))
    csv = _csv(['"Ryles Tube Insertion",,Non Invasive Procedure,payer,'
                'B1,CC014,"no railway use"\n'])
    # Railway claim refused by every crosswalk endpoint
    status, r = client("/api/claims",
                       {"scheme": "railway", "title": "rw-p6",
                        "patient": {}, "portal_raw": "",
                        "extraction": {"departments": []}})
    assert status == 201
    rid = r["claim_id"]
    for path, body in [
        (f"/api/claims/railway/{rid}/crosswalk/import",
         {"csv_text": csv, "commit": True}),
        (f"/api/claims/railway/{rid}/crosswalk/export", {}),
        (f"/api/claims/railway/{rid}/rates",
         {"action": "approve",
          "item_ref": {"dept_index": 0, "item_index": 0},
          "catalogue_code": "CC014", "via": "crosswalk", "note": "x"}),
    ]:
        status, d = client(path, body)
        assert status == 409, (path, status, d)
        err = d["error"].lower()
        assert "railway" in err or "cghs-only" in err
    # Railway claim refuses CGHS crosswalk data at save too
    status, d = client("/api/claims", {
        "scheme": "railway", "title": "rw-p6b", "patient": {},
        "portal_raw": "", "extraction": {"departments": []},
        "crosswalk_imports": [{"source": "x", "at": "t"}],
        "rate_mappings": [{"item_ref": {"dept_index": 0, "item_index": 0},
                           "hospital_description": "X",
                           "catalogue_code": "CC014",
                           "status": "approved", "method":
                           "crosswalk_manual", "reason": "x",
                           "approved_at": "t", "approved_by": "user",
                           "history": [{"action": "approve"}]}]})
    assert status == 400
    # Railway match still returns pending with zero CGHS data
    status, m = client("/api/rates/match", {"scheme": "railway",
                                            "extraction": ext})
    assert status == 200 and m["status"] == "pending_catalogue"
    assert m["items"] == []
    # CGHS crosswalk keeps working, Railway store stays empty
    status, s = client("/api/crosswalk/search", {"query": "Ryles"})
    assert status == 200 and s["records"]
    assert len(rw) == 0


# ===========================================================================
# 14 — direct ward master rates after approval (no multipliers)
# ===========================================================================
def test_direct_master_rates_after_approval(client, catalogue):
    import app.rates as rates
    assert not hasattr(rates, "BASE_RATE_COLUMN")
    assert not hasattr(catalogue, "base_rate_column")
    assert WARD_RATE_COLUMNS == {k: WARD_TO_COLUMN[k]
                                 for k in ("general", "semi", "private")}
    assert set(WARD_RATE_COLUMNS) == {"general", "semi", "private"}

    ext = _synth(_proc("Non Invasive Procedure", "Ryles Tube Insertion",
                       qty="2.00", amount="1620.00"))
    cid = _save(client, ext, "p6-prod")
    a = _analysis(client, ext)
    it = a["items"][0]
    status, d = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": it["ref"], "catalogue_code": "CC014",
        "via": "crosswalk", "note": "reviewed against catalogue"})
    assert status == 200
    assert "base_rate_column" not in d
    assert d["production_enabled"] is True
    a2 = _analysis(client, ext, rate_mappings=d["rate_mappings"],
                   ward="general")
    assert a2["production_enabled"] is True
    assert "ward_multiplier" not in a2
    assert a2["ward_rate_column"] == "rate_general"
    calc = a2["items"][0]["calculation"]
    assert calc["status"] == "calculated"
    assert calc["master_rate_raw"] == "810.00"
    assert calc["ward_rate"] == "810.00"
    assert calc["calculated_amount"] == "1,620.00"
    assert calc["difference"] == "0.00"
    # all three ward master columns preserved verbatim as reference
    assert calc["reference_rates"] == {
        "rate_general": "810.00", "rate_semi_private": "810.00",
        "rate_private": "810.00"}
    assert a2["stats"]["ward_calculated"] == 1
