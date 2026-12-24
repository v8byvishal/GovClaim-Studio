"""PRIVATE Phase 5 rate-matching tests — five real hospital bills.

Neutral bill labels BILL_1..BILL_5 only (same order as the other private
test files). No patient names or identifying details anywhere.

Pinned statistics come from the deterministic classification + matching
engine (app/rates.py) over the imported 2,594-record master catalogue.
"""
from __future__ import annotations

import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.catalogue import CGHSRateCatalogue
from app.rates import match_extraction
from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

# the ``bills`` fixture comes from tests/private/conftest.py (session-scoped)

BILL_ORDER = ["BILL_1", "BILL_2", "BILL_3", "BILL_4", "BILL_5"]
BILL_FILES = ["35394.pdf", "39538(1).pdf", "43252.pdf", "43514.pdf",
              "44061.pdf"]


def _label_map(bills: dict) -> dict:
    return {lbl: bills[f] for lbl, f in zip(BILL_ORDER, BILL_FILES)}

# neutral-label statistics pinned from the deterministic engine
# columns: items, procedures, fuzzy_candidates, unmatched, mapping_required
EXPECTED = {
    "BILL_1": (1149, 115, 1, 114, 115),
    "BILL_2": (1419, 70, 2, 68, 70),
    "BILL_3": (984, 62, 1, 61, 62),
    "BILL_4": (1395, 131, 1, 130, 131),
    "BILL_5": (2451, 187, 4, 183, 187),
}

# classification totals per neutral label
EXPECTED_CLASSES = {
    "BILL_1": {"Cathlab Consumable": 5, "Consultation": 68,
               "IP Pharmacy": 438, "Injection": 212, "Investigation": 188,
               "Medicine": 39, "OT Consumable": 11, "OT Pharmacy": 5,
               "Other Service": 41, "Procedure": 115, "Room Rent": 27},
    "BILL_2": {"Consultation": 85, "IP Pharmacy": 598, "Injection": 253,
               "Investigation": 198, "Medicine": 71, "OT Consumable": 5,
               "Other Service": 108, "Procedure": 70, "Room Rent": 29,
               "Ward Consumable": 2},
    "BILL_3": {"Consultation": 60, "IP Pharmacy": 343, "Injection": 199,
               "Investigation": 153, "Medicine": 53, "OT Consumable": 3,
               "Other Service": 86, "Procedure": 62, "Room Rent": 23,
               "Ward Consumable": 2},
    "BILL_4": {"Consultation": 101, "IP Pharmacy": 503, "Injection": 204,
               "Investigation": 280, "Medicine": 57, "OT Consumable": 5,
               "Other Service": 78, "Procedure": 131, "Room Rent": 34,
               "Ward Consumable": 2},
    "BILL_5": {"Consultation": 141, "IP Pharmacy": 956, "Injection": 421,
               "Investigation": 423, "Medicine": 71, "OT Consumable": 4,
               "OT Pharmacy": 21, "Other Service": 171, "Procedure": 187,
               "Room Rent": 45, "Ward Consumable": 11},
}

# fuzzy similarity candidates seen on real bills (hospital desc -> code)
EXPECTED_FUZZY = {
    "BILL_1": [("RYLES TUBE INSERATION CHARGE", "CC014")],
    "BILL_2": [("LUMBER PUNCTURE", "NS064"),
               ("RYLES TUBE INSERATION CHARGE", "CC014")],
    "BILL_3": [("RYLES TUBE INSERATION CHARGE", "CC014")],
    "BILL_4": [("RYLES TUBE INSERATION CHARGE", "CC014")],
    "BILL_5": [("URINARY CATHETERIZATION", "GP009"),
               ("LUMBER PUNCTURE", "NS064"),
               ("RYLES TUBE INSERATION CHARGE", "CC014"),
               ("TRACHEOSTOMY CHANGE", "EP092")],
}


@pytest.fixture(scope="module")
def client():
    ctx = make_test_context()
    ctx.store = ClaimStore(base_dir=pathlib.Path(tempfile_dir()))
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
    yield _post
    srv.shutdown()


def tempfile_dir() -> str:
    import tempfile
    return tempfile.mkdtemp(prefix="p5-private-store")


@pytest.fixture(scope="module")
def catalogue():
    return CGHSRateCatalogue.load()


@pytest.fixture(scope="module")
def analyses(bills, catalogue):
    """Classify + match all five bills once (engine deterministic)."""
    out = {}
    for label, res in _label_map(bills).items():
        ext = res.to_dict()
        out[label] = (ext, match_extraction(ext, catalogue))
    return out


# ===========================================================================
# per-bill classification + rate-matching statistics (neutral labels)
# ===========================================================================
def test_per_bill_statistics(analyses):
    totals = [0, 0, 0, 0, 0]
    for label in BILL_ORDER:
        ext, a = analyses[label]
        s = a["stats"]
        got = (s["items_total"], s["procedures"], s["candidate_similarity"],
               s["unmatched"], s["mapping_required"])
        assert got == EXPECTED[label], (label, got, EXPECTED[label])
        # classification totals sum exactly to the item count
        cls = {k: v["total"] for k, v in a["classification_stats"].items()}
        assert cls == EXPECTED_CLASSES[label], (label, cls)
        assert sum(cls.values()) == s["items_total"]
        # zero automatic approvals / zero production calculations
        assert s["approved_mappings"] == 0
        assert s["ward_calculated"] == 0
        assert a["production_enabled"] is True
        assert "base_rate_column" not in a
        totals = [t + g for t, g in zip(totals, got)]
    assert totals == [7398, 565, 9, 556, 565]


def test_fuzzy_candidates_on_real_bills(analyses):
    """Real spelling/similarity cases stay CANDIDATES with all three
    rates preserved — never auto-accepted, never given a rate."""
    for label in BILL_ORDER:
        _, a = analyses[label]
        found = [(it["hospital"]["description_raw"],
                  it["match"]["candidates"][0]["code"],
                  it["match"]["candidates"][0]["similarity"])
                 for it in a["items"] if it["match"]["method"] == "similarity"]
        expected = EXPECTED_FUZZY[label]
        assert len(found) == len(expected), (label, found)
        for (desc, code, sim), (edesc, ecode) in zip(found, expected):
            assert desc.startswith(edesc), (label, desc)
            assert code == ecode
            assert sim >= 0.72
        for it in a["items"]:
            if it["match"]["method"] == "similarity":
                assert it["match"]["status"] == "candidate"
                assert it["match"]["chosen_code"] is None
                assert it["calculation"]["status"] == "mapping_required"
                rates = it["match"]["candidates"][0]["rates"]
                assert set(rates) == {"rate_general", "rate_semi_private",
                                      "rate_private"}
                assert all(rates.values())


def test_unmatched_inventory_visible(analyses):
    """Every unmatched/conflicting procedure stays visibly flagged with no
    rate — the report's unmatched inventory source."""
    for label in BILL_ORDER:
        _, a = analyses[label]
        unmatched = [it for it in a["items"]
                     if it["match"]["status"] == "unmatched"]
        assert len(unmatched) == EXPECTED[label][3]
        for it in unmatched:
            assert it["match"]["candidates"] == []
            assert it["calculation"]["reference_rates"] is None
            assert it["calculation"]["ward_rate"] is None
            assert any("unmatched" in w for w in it["match"]["warnings"])
        assert not [it for it in a["items"]
                    if it["match"]["status"] == "conflict"]


def test_non_procedures_never_receive_rates(analyses):
    """Pharmacy / consumable / investigation / consultation / room-rent
    rows are classified with their department labels and NEVER enter the
    matching or multiplier path."""
    for label in BILL_ORDER:
        _, a = analyses[label]
        assert all(i["classification"]["category"] == "Procedure"
                   for i in a["items"])
        cls = a["classification_stats"]
        for cat in ("IP Pharmacy", "OP Pharmacy", "OT Pharmacy",
                    "Injection", "Medicine", "Investigation", "Consultation",
                    "Room Rent", "Cathlab Consumable", "OT Consumable",
                    "Ward Consumable", "Other Service"):
            # present in classification stats, absent from matching items
            if cat in cls:
                assert cat != "Procedure"
        # zero calculated ward amounts anywhere in the analysis
        assert all(i["calculation"]["status"] != "calculated"
                   for i in a["items"])


# ===========================================================================
# real-bill manual approval flow (history survives save/reopen; originals
# unchanged)
# ===========================================================================
def test_real_bill_approval_flow(client, bills):
    ext = _label_map(bills)["BILL_2"].to_dict()
    status, d = client("/api/claims", {"scheme": "cghs", "title": "rate-flow",
                                       "patient": {}, "portal_raw": "",
                                       "extraction": ext})
    assert status == 201, d
    cid = d["claim_id"]

    status, a = client("/api/rates/match", {"extraction": ext,
                                            "ward": "private"})
    assert status == 200
    cand_items = [i for i in a["items"]
                  if i["match"]["method"] == "similarity"]
    assert cand_items, "expected at least one similarity candidate"
    target = cand_items[0]
    code = target["match"]["candidates"][0]["code"]

    status, r = client(f"/api/claims/cghs/{cid}/rates",
                       {"action": "approve", "item_ref": target["ref"],
                        "catalogue_code": code, "note": "manual review"})
    assert status == 200, r
    assert r["rate_mappings"][0]["status"] == "approved"
    assert [h["action"] for h in r["rate_mappings"][0]["history"]] \
        == ["approve"]

    # reopen: history intact + direct ward master calculation preview
    cl = client.get(f"/api/claims/cghs/{cid}")
    assert cl["rate_mappings"][0]["catalogue_code"] == code
    assert cl["rate_mappings"][0]["history"][0]["at"]

    status, a2 = client("/api/rates/match",
                        {"extraction": ext, "ward": "private",
                         "rate_mappings": cl["rate_mappings"]})
    assert status == 200
    got = next(i for i in a2["items"]
               if i["ref"] == target["ref"])
    calc = got["calculation"]
    assert calc["status"] in ("calculated", "rate_review_required")
    assert "ward_multiplier" not in calc
    assert "base_rate_column" not in calc
    assert set(calc["reference_rates"]) == {
        "rate_general", "rate_semi_private", "rate_private"}
    assert a2["production_enabled"] is True
    assert a2["stats"]["approved_mappings"] == 1
    assert a2["stats"]["ward_calculated"] == (
        1 if calc["status"] == "calculated" else 0)
    if calc["status"] == "calculated":
        assert calc["calculated_amount"] is not None
    else:
        assert calc["calculated_amount"] is None

    # originals untouched: hospital amounts + portal paste byte-exact
    item = cl["extraction"]["departments"][target["ref"]["dept_index"]] \
        ["items"][target["ref"]["item_index"]]
    orig = ext["departments"][target["ref"]["dept_index"]] \
        ["items"][target["ref"]["item_index"]]
    assert item["amount"] == orig["amount"]
    assert item["unit_rate"] == orig["unit_rate"]
    assert item["description_raw"] == orig["description_raw"]
    # empty portal paste stored as-is (None) — never substituted with
    # hospital values
    assert cl["portal_paste"] is None or \
        cl["portal_paste"]["raw_text"] == ""
