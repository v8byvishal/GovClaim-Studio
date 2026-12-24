"""PRIVATE Phase 6 crosswalk tests — five real hospital bills.

Neutral bill labels BILL_1..BILL_5 only. No patient names or identifying
details. Coverage statistics are computed from the deterministic engine
WITHOUT any mappings — approvals performed by workflow tests are never
invented to improve coverage numbers.
"""
from __future__ import annotations

import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.catalogue import CGHSRateCatalogue, RailwayRateCatalogue
from app.rates import match_extraction
from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

# bills fixture comes from tests/private/conftest.py (session-scoped)

BILL_ORDER = ["BILL_1", "BILL_2", "BILL_3", "BILL_4", "BILL_5"]
BILL_FILES = ["35394.pdf", "39538(1).pdf", "43252.pdf", "43514.pdf",
              "44061.pdf"]

# coverage with NO mappings (honest baseline — zero invented approvals)
# columns: total, approved, unmapped, rejected, conflicting,
#          pending_import, pending_review
EXPECTED_COVERAGE = {
    "BILL_1": (115, 0, 114, 0, 0, 0, 115),
    "BILL_2": (70, 0, 68, 0, 0, 0, 70),
    "BILL_3": (62, 0, 61, 0, 0, 0, 62),
    "BILL_4": (131, 0, 130, 0, 0, 0, 131),
    "BILL_5": (187, 0, 183, 0, 0, 0, 187),
}

TEMPLATE = (pathlib.Path(__file__).resolve().parents[2]
            / "app" / "static" / "crosswalk_template.csv")


def _label_map(bills: dict) -> dict:
    return {lbl: bills[f] for lbl, f in zip(BILL_ORDER, BILL_FILES)}


@pytest.fixture(scope="module")
def client():
    ctx = make_test_context()
    ctx.store = ClaimStore(
        base_dir=pathlib.Path(tempfile_dir()))
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def _post(path, obj, timeout=120):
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
    _post.ctx = ctx
    yield _post
    srv.shutdown()


def tempfile_dir() -> str:
    import tempfile
    return tempfile.mkdtemp(prefix="p6-private-store")


@pytest.fixture(scope="module")
def catalogue():
    return CGHSRateCatalogue.load()


@pytest.fixture(scope="module")
def analyses(bills, catalogue):
    out = {}
    for label, res in _label_map(bills).items():
        ext = res.to_dict()
        out[label] = (ext, match_extraction(ext, catalogue))
    return out


# ===========================================================================
# coverage statistics for all five bills (neutral labels, zero approvals)
# ===========================================================================
def test_coverage_statistics_five_bills(analyses):
    totals = [0] * 7
    for label in BILL_ORDER:
        _, a = analyses[label]
        c = a["coverage"]
        got = (c["total_procedures"], c["approved"], c["unmapped"],
               c["rejected"], c["conflicting"], c["pending_import"],
               c["pending_review"])
        assert got == EXPECTED_COVERAGE[label], (label, got)
        # with no mappings at all: every procedure awaits review and the
        # unmatched ones are the unmapped set
        assert c["approved"] == 0 and c["rejected"] == 0
        assert c["pending_import"] == 0 and c["conflicting"] == 0
        assert c["pending_review"] == c["total_procedures"]
        # no flags can exist without mappings
        assert all(not it["flags"] for it in a["items"])
        totals = [t + g for t, g in zip(totals, got)]
    assert totals == [565, 0, 556, 0, 0, 0, 565]


def test_real_lookup_and_manual_workflow(client, bills, catalogue):
    """End-to-end on a real bill: catalogue lookup, explicit approval
    with reason, revise, export, reopen — production stays disabled."""
    ext = _label_map(bills)["BILL_2"].to_dict()
    # 1) exact catalogue lookup for a real candidate
    status, s = client("/api/crosswalk/search", {"query": "CC014"})
    assert status == 200 and s["records"][0]["code"] == "CC014"
    assert s["records"][0]["rates"] == {"rate_general": "810.00",
                                        "rate_semi_private": "810.00",
                                        "rate_private": "810.00"}
    status, s2 = client("/api/crosswalk/search",
                        {"query": "Ryles Tube Insertion"})
    assert s2["records"][0]["code"] == "CC014"

    # 2) save the real claim and find the real Ryles row
    status, d = client("/api/claims", {"scheme": "cghs", "title": "xw-flow",
                                       "patient": {}, "portal_raw": "",
                                       "extraction": ext})
    assert status == 201, d
    cid = d["claim_id"]
    status, a = client("/api/rates/match", {"extraction": ext,
                                            "ward": "general"})
    assert status == 200
    target = next(i for i in a["items"]
                  if i["hospital"]["description_raw"] ==
                  "RYLES TUBE INSERATION CHARGE")
    code = target["match"]["candidates"][0]["code"]
    assert code == "CC014" and target["match"]["status"] == "candidate"

    # 3) explicit crosswalk approval (a user decision, reason recorded)
    status, r = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": target["ref"],
        "catalogue_code": code, "via": "crosswalk",
        "note": "billing review: ryles tube insertion charge"})
    assert status == 200, r
    e = r["rate_mappings"][0]
    assert e["status"] == "approved" and e["method"] == "crosswalk_manual"
    assert e["version"] == 1
    assert e["bill_reference"]["source_file"]
    assert e["catalogue_rates"]["rate_private"] == "810.00"

    # 4) revise to a different catalogue entry — versioned history
    status, r2 = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": target["ref"],
        "catalogue_code": "NS064", "via": "crosswalk",
        "note": "second review changed the decision"})
    assert status == 200
    e = r2["rate_mappings"][0]
    assert e["version"] == 2
    assert [h["action"] for h in e["history"]] == ["approve", "revise"]

    # 5) reopen: history intact; export approved CSV carries the mapping
    cl = client.get(f"/api/claims/cghs/{cid}")
    assert cl["rate_mappings"][0]["version"] == 2
    status, exp = client(f"/api/claims/cghs/{cid}/crosswalk/export", {})
    assert status == 200 and exp["rows"] == 1
    line = exp["csv"].splitlines()[1]
    assert "NS064" in line and "RYLES TUBE INSERATION CHARGE" in line
    # the export carries the three rates of the CHOSEN entry only
    assert "2700.00,2700.00,2700.00" in line

    # 6) originals untouched + production still disabled
    orig = ext["departments"][target["ref"]["dept_index"]] \
        ["items"][target["ref"]["item_index"]]
    got = cl["extraction"]["departments"][target["ref"]["dept_index"]] \
        ["items"][target["ref"]["item_index"]]
    assert got["amount"] == orig["amount"]
    assert got["description_raw"] == orig["description_raw"]
    assert cl["portal_paste"] is None
    status, a2 = client("/api/rates/match",
                        {"extraction": ext, "ward": "general",
                         "rate_mappings": cl["rate_mappings"]})
    assert a2["production_enabled"] is True
    calc = next(i for i in a2["items"] if i["ref"] == target["ref"]) \
        ["calculation"]
    assert calc["status"] == "calculated"
    assert "ward_multiplier" not in calc
    assert calc["ward_rate"] == "2,700.00"
    assert calc["reference_rates"]["rate_general"] == "2700.00"


def test_real_csv_import_stays_pending_until_approved(client, bills):
    """A CSV row for a real hospital description imports as PENDING —
    never approved by the import itself."""
    ext = _label_map(bills)["BILL_1"].to_dict()
    status, d = client("/api/claims", {"scheme": "cghs", "title": "xw-csv",
                                       "patient": {}, "portal_raw": "",
                                       "extraction": ext})
    cid = d["claim_id"]
    csv = ("hospital_description,hospital_code,department,payer_group,"
           "bill_reference,catalogue_code,reason\n"
           '"RYLES TUBE INSERATION CHARGE",,Non Invasive Procedure,payer,'
           'BILL_1,CC014,"real bill row reviewed manually"\n')
    status, p = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "bill1_review.csv"})
    assert status == 200 and p["preview"]["summary"]["ok"] == 1
    status, c = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "bill1_review.csv",
                        "commit": True})
    assert status == 200 and c["applied"] == 1
    assert c["rate_mappings"][0]["status"] == "pending"
    assert c["crosswalk_imports"][0]["source"] == "bill1_review.csv"
    # coverage reflects pending only — still zero approved
    status, a = client("/api/rates/match",
                       {"extraction": ext, "ward": "semi",
                        "rate_mappings": c["rate_mappings"]})
    assert a["coverage"]["pending_import"] == 1
    assert a["coverage"]["approved"] == 0
    # no rate while pending
    row = next(i for i in a["items"]
               if i["hospital"]["description_raw"] ==
               "RYLES TUBE INSERATION CHARGE")
    assert row["calculation"]["status"] == "mapping_required"

    # approving the pending row is an explicit workbench action
    status, r = client(f"/api/claims/cghs/{cid}/rates", {
        "action": "approve", "item_ref": row["ref"],
        "catalogue_code": "CC014", "via": "crosswalk",
        "note": "confirmed against catalogue after import"})
    assert status == 200
    assert r["rate_mappings"][0]["status"] == "approved"
    assert r["rate_mappings"][0]["version"] == 2   # pending v1 -> approved v2
    assert [h["action"] for h in r["rate_mappings"][0]["history"]] == \
        ["import", "approve"]


def test_template_csv_against_real_bill(client, bills):
    """The shipped template is harmless against a real bill: its EXAMPLE
    row resolves to nothing and imports zero rows."""
    ext = _label_map(bills)["BILL_3"].to_dict()
    status, d = client("/api/claims", {"scheme": "cghs", "title": "xw-tpl",
                                       "patient": {}, "portal_raw": "",
                                       "extraction": ext})
    cid = d["claim_id"]
    text = TEMPLATE.read_text(encoding="utf-8")
    status, p = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": text, "source": "crosswalk_template.csv"})
    assert status == 200
    assert p["preview"]["summary"]["invalid"] == 1
    assert p["preview"]["applied_would_be"] == 0
    status, c = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": text, "source": "crosswalk_template.csv",
                        "commit": True})
    assert c["applied"] == 0 and c["rate_mappings"] == []


def test_encrypted_storage_and_isolation_real(client, bills, catalogue):
    """Real claim file holds crosswalk data only as ciphertext; Railway
    store stays empty and Railway endpoints refuse CGHS crosswalks."""
    ext = _label_map(bills)["BILL_4"].to_dict()
    status, d = client("/api/claims", {"scheme": "cghs", "title": "xw-enc",
                                       "patient": {}, "portal_raw": "",
                                       "extraction": ext})
    cid = d["claim_id"]
    csv = ("hospital_description,hospital_code,department,payer_group,"
           "bill_reference,catalogue_code,reason\n"
           '"RYLES TUBE INSERATION CHARGE",,Non Invasive Procedure,payer,'
           'BILL_4,CC014,"encrypted storage check"\n')
    status, c = client(f"/api/claims/cghs/{cid}/crosswalk/import",
                       {"csv_text": csv, "source": "enc.csv",
                        "commit": True})
    assert c["applied"] == 1
    # the claim file on disk holds crosswalk data only as ciphertext
    path = client.ctx.store.base_dir / "cghs" / f"{cid}.json"
    raw = path.read_bytes()
    envelope = json.loads(raw)
    assert envelope["__gcs_enc"] in (True, 1)
    assert b"RYLES TUBE" not in raw and b"CC014" not in raw
    cl = client.get(f"/api/claims/cghs/{cid}")
    assert cl["rate_mappings"][0]["status"] == "pending"

    # Railway isolation (store + endpoints)
    rw = RailwayRateCatalogue()
    assert len(rw) == 0 and rw.status["status"] == "pending_catalogue"
    status, r = client("/api/claims",
                       {"scheme": "railway", "title": "rw-xw",
                        "patient": {}, "portal_raw": "",
                        "extraction": {"departments": []}})
    status2, d2 = client(f"/api/claims/railway/{r['claim_id']}"
                         f"/crosswalk/export", {})
    assert status2 == 409
    status3, m = client("/api/rates/match", {"scheme": "railway",
                                             "extraction": ext})
    assert m["items"] == [] and m["status"] == "pending_catalogue"
    assert len(catalogue) == 2594
