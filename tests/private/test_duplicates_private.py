"""Phase 4 private verification — duplicate detection against the five
actual hospital bills (workspace-only, never distributed).

Neutral labels BILL_1..BILL_5 are assigned in a fixed order; no filenames or
patient-identifying information appear in distributable test files.
"""
from __future__ import annotations

import copy
import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.duplicates import analyze
from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

# fixed neutral order (private workspace only)
BILL_ORDER = ["35394.pdf", "39538(1).pdf", "43252.pdf", "43514.pdf", "44061.pdf"]
LABELS = ["BILL_1", "BILL_2", "BILL_3", "BILL_4", "BILL_5"]

# Deterministic candidate statistics pinned from the extraction engine
EXPECTED_STATS = {
    "BILL_1": {"items_total": 1149, "items_in_scope": 730,
               "items_out_of_scope": 419, "groups_total": 96,
               "rows_in_groups": 642, "groups_high": 0,
               "groups_review": 92, "groups_blocked": 4, "composites": 4},
    "BILL_2": {"items_total": 1419, "items_in_scope": 936,
               "items_out_of_scope": 483, "groups_total": 119,
               "rows_in_groups": 847, "groups_high": 0,
               "groups_review": 111, "groups_blocked": 8, "composites": 0},
    "BILL_3": {"items_total": 984, "items_in_scope": 603,
               "items_out_of_scope": 381, "groups_total": 87,
               "rows_in_groups": 531, "groups_high": 0,
               "groups_review": 81, "groups_blocked": 6, "composites": 3},
    "BILL_4": {"items_total": 1395, "items_in_scope": 775,
               "items_out_of_scope": 620, "groups_total": 100,
               "rows_in_groups": 661, "groups_high": 0,
               "groups_review": 96, "groups_blocked": 4, "composites": 0},
    "BILL_5": {"items_total": 2451, "items_in_scope": 1489,
               "items_out_of_scope": 962, "groups_total": 143,
               "rows_in_groups": 1351, "groups_high": 0,
               "groups_review": 137, "groups_blocked": 6, "composites": 2},
}

_dumps = json.dumps


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    ctx = make_test_context()
    claims_base = pathlib.Path(tmp_path_factory.mktemp("dup-private-claims"))
    ctx.store = ClaimStore(base_dir=claims_base)
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    class _Resp:
        def __init__(self, status, body):
            self.status_code = status
            self._body = body

        def get_json(self):
            return json.loads(self._body) if self._body else {}

        def get_data(self, as_text=False):
            return self._body if as_text else self._body.encode("utf-8")

    class _Client:
        def _do(self, req):
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    return _Resp(resp.status, resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return _Resp(exc.code, exc.read().decode("utf-8"))

        def post(self, path, json=None):
            data = _dumps(json).encode("utf-8") if json is not None else b""
            req = urllib.request.Request(
                base + path, data=data,
                headers={"Content-Type": "application/json", **auth_headers(base)}, method="POST")
            return self._do(req)

        def get(self, path):
            return self._do(urllib.request.Request(base + path, method="GET", headers=auth_headers(base)))

    api = _Client()
    api.claims_base = claims_base
    try:
        yield api
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _label_map(bills) -> dict:
    return {lbl: bills[f] for lbl, f in zip(LABELS, BILL_ORDER)}


# ---------------------------------------------------------------------------
# Per-bill candidate statistics (neutral labels)
# ---------------------------------------------------------------------------

def test_per_bill_candidate_statistics(bills):
    for lbl, res in _label_map(bills).items():
        stats = analyze(res.to_dict())["stats"]
        assert stats == EXPECTED_STATS[lbl], f"{lbl}: {stats}"


def test_scope_excludes_service_charges(bills):
    """Repeated consultations/investigations/room rent are normal billing,
    not duplicate products — they must never become candidates."""
    for lbl, res in _label_map(bills).items():
        a = analyze(res.to_dict())
        assert a["stats"]["items_out_of_scope"] > 0, lbl
        for g in a["groups"]:
            assert "CONSULTATION" not in g["base_name"], lbl
            assert "ROOM RENT" not in g["base_name"], lbl
            assert "X RAY" not in g["base_name"], lbl


# ---------------------------------------------------------------------------
# Same product with different PMIS references (real-world case)
# ---------------------------------------------------------------------------

def test_real_different_pmis_still_candidates(bills):
    found_pmis_multi = False
    found_enema_group = False
    for lbl, res in _label_map(bills).items():
        a = analyze(res.to_dict())
        for g in a["groups"]:
            if g["evidence"]["distinct_pmis"] >= 2:
                found_pmis_multi = True
                # PMIS differences never block and never split a group
                assert not any("pmis" in b.lower() for b in g["block_reasons"])
            names = " ".join(r["item_name"] for r in g["rows"])
            if "ENEMA" in names and g["evidence"]["distinct_pmis"] >= 2:
                found_enema_group = True
                assert g["mergeable"] is True, lbl
    assert found_pmis_multi, "expected real rows with differing PMIS refs"
    assert found_enema_group, "expected the real enema rows to group"


# ---------------------------------------------------------------------------
# Correctly rejected false-positive matches (real data)
# ---------------------------------------------------------------------------

def test_real_false_positives_blocked(bills):
    by_label = _label_map(bills)
    expectations = {
        "BILL_1": [("STORVAS", "strength")],        # 40MG vs 80MG
        "BILL_2": [("ATORVA", "strength"),          # 40MG vs 20MG + pack
                   ("ATORVA", "pack")],
        "BILL_4": [("AZEE", "formulation")],        # injection vs tablet
    }
    for lbl, checks in expectations.items():
        a = analyze(by_label[lbl].to_dict())
        for base, reason in checks:
            hits = [g for g in a["groups"]
                    if g["base_name"] == base and g["confidence"] == "blocked"]
            assert hits, f"{lbl}: expected blocked group {base}"
            assert any(reason in b for b in hits[0]["block_reasons"]), \
                f"{lbl} {base}: {hits[0]['block_reasons']}"
    # LOX gel vs LOX injection blocked wherever it occurs
    for lbl, res in by_label.items():
        for g in analyze(res.to_dict())["groups"]:
            if g["base_name"] == "LOX":
                assert g["confidence"] == "blocked", lbl
                assert any("formulation" in b or "strength" in b
                           for b in g["block_reasons"])


# ---------------------------------------------------------------------------
# Composite `+` lines on a real bill (decomposition, never financial split)
# ---------------------------------------------------------------------------

def test_real_composite_bronchoscopy_never_splits_amount(bills):
    res = bills["43252.pdf"]
    ext = res.to_dict()
    snapshot = copy.deepcopy(ext)
    a = analyze(ext)
    comps = [c for c in a["composites"]
             if c["kind"] == "multi_reference_line"]
    assert len(comps) == 1
    c = comps[0]
    assert c["code_parts"] == ["COMPLETE BRONCHOSCOPY", "BAL/BIOPSY/BRUSH"]
    assert c["financial_split"] is False
    assert c["qty"] == "1.00"
    assert c["amount"] == "9900.00"
    assert "3012400" in c["references"] and "1674554" in c["references"]
    # analysis never touches the extraction: still one line, one amount
    assert ext == snapshot
    item = ext["departments"][c["dept_index"]]["items"][c["item_index"]]
    assert item["amount"] == "9900.00" and item["qty"] == "1.00"


def test_real_reference_separator_composites(bills):
    """'++' rows (name ++ HSN/PMIS) decompose to the name only; the HSN and
    PMIS stay in their own reference fields; amounts untouched."""
    total = 0
    for lbl, res in _label_map(bills).items():
        a = analyze(res.to_dict())
        for c in a["composites"]:
            if c["kind"] == "reference_separator":
                total += 1
                assert c["financial_split"] is False
                assert "++" not in " ".join(c["code_parts"])
                assert c["amount"] not in (None, "")
    assert total == 7   # 4 + 0 + 2 + 0 + 1 '++' separator rows across bills


# ---------------------------------------------------------------------------
# Merge + undo + reopen evidence on a real bill
# ---------------------------------------------------------------------------

def test_real_merge_undo_reopen_evidence(client, bills):
    res = bills["43252.pdf"]
    ext = res.to_dict()
    snapshot = copy.deepcopy(ext)
    analysis = analyze(ext)
    # choose a mergeable real group (all real groups carry review confidence
    # because the source rarely prints a measurement unit)
    group = next(g for g in analysis["groups"] if g["mergeable"])
    cid = group["candidate_id"]
    row_count = group["row_count"]
    src_amounts = [r["amount"] for r in group["rows"]]

    # save draft with the real extraction
    r = client.post("/api/claims", json={
        "scheme": "cghs", "title": "Phase 4 private merge evidence",
        "patient": {"patient_name": "PRIVATE"},
        "portal_raw": "", "extraction": ext})
    assert r.status_code in (200, 201), r.get_data(as_text=True)
    claim_id = r.get_json()["claim_id"]

    # approve (review confidence -> explicit acknowledgement required)
    res1 = client.post(f"/api/claims/cghs/{claim_id}/duplicates", json={
        "action": "approve", "candidate_id": cid,
        "acknowledge_missing": True})
    assert res1.status_code == 200, res1.get_data(as_text=True)
    d = res1.get_json()["decisions"][0]
    m = d["merged"]
    assert d["status"] == "active"
    assert m["row_count"] == row_count
    # aggregation equals the sum of the real source amounts (no double-count)
    from decimal import Decimal
    from app.money import money_str, parse_money
    expected = sum(parse_money(a) for a in src_amounts if a is not None)
    assert m["amount_total"] == money_str(expected)
    assert ext == snapshot                       # sources never modified

    # reopen: active merge + full history restored (stored encrypted)
    reopened = client.get(f"/api/claims/cghs/{claim_id}").get_json()
    d2 = reopened["duplicate_decisions"][0]
    assert d2["status"] == "active"
    assert d2["merged"]["amount_total"] == m["amount_total"]
    assert d2["history"][-1]["action"] == "approve"
    assert reopened["extraction"] == snapshot

    # undo -> originals restored, history preserved, never silent again
    res2 = client.post(f"/api/claims/cghs/{claim_id}/duplicates", json={
        "action": "undo", "candidate_id": cid})
    assert res2.status_code == 200
    d3 = res2.get_json()["decisions"][0]
    assert d3["status"] == "undone"
    assert [h["action"] for h in d3["history"]] == ["approve", "undo"]
    assert d3["merged"]["amount_total"] == m["amount_total"]  # audit kept
    again = client.post(f"/api/claims/cghs/{claim_id}/duplicates", json={
        "action": "undo", "candidate_id": cid})
    assert again.status_code == 409            # no silent double-undo

    # reopen AFTER the undo: the undone state is what a draft carries
    after_undo = client.get(f"/api/claims/cghs/{claim_id}").get_json()
    assert after_undo["duplicate_decisions"][0]["status"] == "undone"
    assert after_undo["extraction"] == snapshot

    # re-save the reopened draft: the UNDONE merge stays undone
    resave = client.post("/api/claims", json={
        "scheme": "cghs", "title": "resave", "patient": {},
        "portal_raw": "", "extraction": after_undo["extraction"],
        "duplicate_decisions": after_undo["duplicate_decisions"]})
    assert resave.status_code in (200, 201), resave.get_data(as_text=True)
    final = client.get(
        f"/api/claims/cghs/{resave.get_json()['claim_id']}").get_json()
    dfinal = final["duplicate_decisions"][0]
    assert dfinal["status"] == "undone"
    assert [h["action"] for h in dfinal["history"]] == ["approve", "undo"]
    assert final["extraction"] == snapshot
