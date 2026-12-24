"""Phase 4 — duplicate detection, review and reversible merge (focused tests).

Distributable: synthetic extraction payloads only — no patient PDFs and no
patient-identifying information. Real-bill verification lives in
tests/private/test_duplicates_private.py (workspace-only).

The 13 mandated scenarios are covered as:
  1 exact duplicate detection          8 different rates preserved
  2 same item, different PMIS         9 exact qty/amount aggregation
  3 different strengths must not merge 10 no double-counting
  4 different formulations must not    11 undo restores originals
     merge                           12 save/reopen preserves decisions
  5 different units must not merge    13 composite `+` decomposition
  6 different payer groups separate      duplicates no financial amounts
  7 similar names never auto-merge
"""
from __future__ import annotations

import copy
import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

_dumps = json.dumps


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """Real HTTP server with an isolated claims dir (same pattern as the
    other distributable test modules)."""
    ctx = make_test_context()
    claims_base = pathlib.Path(tmp_path_factory.mktemp("dup-claims"))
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
                with urllib.request.urlopen(req, timeout=30) as resp:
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


# ---------------------------------------------------------------------------
# Synthetic fixtures (clearly labelled — NOT real bill content)
# ---------------------------------------------------------------------------

def item(**kw):
    base = {
        "department": "IP Pharmacy", "section": "payer", "sl_no": "1",
        "service_code": "SYN100", "description_raw": "", "item_name": "",
        "hsn": "30049099", "pmis_reference": "100000001",
        "alias_parts": [], "qty": "1.00", "unit": "each",
        "unit_rate": "10.00", "amount": "10.00", "source_page": 5,
    }
    base.update(kw)
    if not base["description_raw"]:
        base["description_raw"] = base["item_name"] + " ( HSN:30049099 ) (PMIS" + base["pmis_reference"] + " )"
    return base


def extraction(items, dept="IP Pharmacy", section="payer"):
    return {
        "source": {"filename": "SYNTHETIC.pdf", "sha256": "0" * 64,
                   "pages": 5, "scheme": "cghs"},
        "departments": [{"name": dept, "section": section, "pages": [5],
                         "printed_subtotals": [], "printed_dept_total": None,
                         "computed_total": "0.00", "items": items}],
        "stats": {"department_count": 1, "item_count": len(items)},
        "warnings": [],
    }


def analyze(client, ext):
    r = client.post("/api/duplicates/analyze", json={"extraction": ext})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def save_claim(client, ext, decisions=None):
    payload = {"scheme": "cghs", "title": "Phase 4 synthetic",
               "patient": {"patient_name": "SYNTHETIC PATIENT"},
               "portal_raw": "", "extraction": ext}
    if decisions is not None:
        payload["duplicate_decisions"] = decisions
    r = client.post("/api/claims", json=payload)
    assert r.status_code in (200, 201), r.get_data(as_text=True)
    return r.get_json()["claim_id"]


def load_claim(client, claim_id, scheme="cghs"):
    r = client.get(f"/api/claims/{scheme}/{claim_id}")
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def act(client, claim_id, action, cid, **extra):
    body = {"action": action, "candidate_id": cid}
    body.update(extra)
    return client.post(f"/api/claims/cghs/{claim_id}/duplicates", json=body)


# --- scenario builders -----------------------------------------------------

def exact_pair(**overrides):
    """Two rows of one product with full identity evidence."""
    rows = []
    for i, pmis in enumerate(("200000001", "200000002"), start=1):
        kw = dict(item_name="SYNTHETIC INJECTION 500MG",
                  sl_no=str(i), pmis_reference=pmis,
                  qty="2.00", unit_rate="25.50", amount="51.00")
        kw.update(overrides)
        rows.append(item(**kw))
    return rows


# ---------------------------------------------------------------------------
# 1–2, 7. Candidate identification
# ---------------------------------------------------------------------------

def test_exact_duplicate_detection(client):
    a = analyze(client, extraction(exact_pair()))
    assert a["stats"]["groups_total"] == 1
    g = a["groups"][0]
    assert g["row_count"] == 2
    assert g["confidence"] == "high"       # strength+form+unit all present
    assert g["mergeable"] is True
    assert g["block_reasons"] == []


def test_same_item_different_pmis_still_candidate(client):
    a = analyze(client, extraction(exact_pair()))
    g = a["groups"][0]
    assert g["evidence"]["distinct_pmis"] == 2
    assert g["mergeable"] is True          # PMIS is evidence, not identity
    assert not any("pmis" in b.lower() for b in g["block_reasons"])
    assert any("PMIS" in d for d in g["differences"])


def test_similar_names_never_group(client):
    rows = [
        item(item_name="SYNTHETIC PARACETAMOL 500MG TABLET", sl_no="1"),
        item(item_name="SYNTHETIC PARACETAMOL 500MG TABLET PLUS", sl_no="2",
             pmis_reference="200000009"),
    ]
    a = analyze(client, extraction(rows))
    assert a["stats"]["groups_total"] == 0     # no fuzzy matching at all


# ---------------------------------------------------------------------------
# 3–6. Strict identity safeguards
# ---------------------------------------------------------------------------

def test_different_strengths_blocked_and_refused(client):
    rows = [
        item(item_name="SYNTHETIC DRUG 1GM INJECTION", sl_no="1"),
        item(item_name="SYNTHETIC DRUG 1.5GM INJECTION", sl_no="2",
             pmis_reference="200000007", unit_rate="40.00", amount="40.00"),
    ]
    a = analyze(client, extraction(rows))
    g = a["groups"][0]
    assert g["confidence"] == "blocked"
    assert g["mergeable"] is False
    assert any("strength" in b for b in g["block_reasons"])
    # server refuses approval even when explicitly requested
    cid = save_claim(client, extraction(rows))
    res = act(client, cid, "approve", g["candidate_id"])
    assert res.status_code == 409
    assert "identity safeguards" in res.get_json()["error"]
    # nothing merged
    assert load_claim(client, cid)["duplicate_decisions"] == []


def test_different_formulations_blocked(client):
    rows = [
        item(item_name="SYNTHETIC SUBSTANCE 500MG TABLET", sl_no="1"),
        item(item_name="SYNTHETIC SUBSTANCE 500MG INJECTION", sl_no="2",
             pmis_reference="200000008"),
    ]
    a = analyze(client, extraction(rows))
    g = a["groups"][0]
    assert g["confidence"] == "blocked"
    assert any("formulation" in b for b in g["block_reasons"])


def test_different_units_blocked(client):
    rows = [
        item(item_name="SYNTHETIC SOLUTION 10ML", unit="ml", sl_no="1"),
        item(item_name="SYNTHETIC SOLUTION 10ML", unit="each", sl_no="2",
             pmis_reference="200000010"),
    ]
    a = analyze(client, extraction(rows))
    g = a["groups"][0]
    assert g["confidence"] == "blocked"
    assert any("unit" in b for b in g["block_reasons"])


def test_different_payer_groups_never_grouped(client):
    # identical product, one row payer / one row patient_payable
    rows = [
        item(item_name="SYNTHETIC PRODUCT 500MG", section="payer", sl_no="1"),
        item(item_name="SYNTHETIC PRODUCT 500MG", section="patient_payable",
             sl_no="2", pmis_reference="200000011"),
    ]
    a = analyze(client, extraction(rows))
    assert a["stats"]["groups_total"] == 0        # separate payer groups
    # even across departments: never grouped
    ext = extraction(rows[:1])
    ext["departments"].append({
        "name": "OT Pharmacy", "section": "payer", "pages": [6],
        "printed_subtotals": [], "printed_dept_total": None,
        "computed_total": "0.00",
        "items": [dict(rows[1], department="OT Pharmacy")]})
    a2 = analyze(client, ext)
    assert a2["stats"]["groups_total"] == 0


# ---------------------------------------------------------------------------
# 8–10. Merge behaviour
# ---------------------------------------------------------------------------

def test_different_rates_preserved_and_flagged(client):
    rows = exact_pair()
    rows[1]["unit_rate"] = "30.00"
    rows[1]["amount"] = "60.00"
    ext = extraction(rows)
    cid = save_claim(client, ext)
    g = analyze(client, ext)["groups"][0]
    res = act(client, cid, "approve", g["candidate_id"], acknowledge_missing=True)
    assert res.status_code == 200, res.get_data(as_text=True)
    d = res.get_json()["decisions"][0]
    m = d["merged"]
    assert m["rate_difference"] is True
    rates = {r["unit_rate"] for r in m["rates"]}
    assert rates == {"25.50", "30.00"}            # BOTH source rates retained
    amounts = {r["amount"] for r in m["rates"]}
    assert amounts == {"51.00", "60.00"}          # per-row amounts retained
    assert m["amount_total"] == "111.00"


def test_quantity_and_amount_aggregation_exact(client):
    rows = exact_pair()
    rows[0]["qty"] = "0.10"; rows[0]["unit_rate"] = "33.33"; rows[0]["amount"] = "33.33"
    rows[1]["qty"] = "0.20"; rows[1]["unit_rate"] = "66.67"; rows[1]["amount"] = "66.67"
    ext = extraction(rows)
    cid = save_claim(client, ext)
    g = analyze(client, ext)["groups"][0]
    res = act(client, cid, "approve", g["candidate_id"], acknowledge_missing=True)
    m = res.get_json()["decisions"][0]["merged"]
    assert m["qty_total"] == "0.30"               # Decimal, not float
    assert m["amount_total"] == "100.00"          # paise-exact


def test_no_double_counting_and_sources_untouched(client):
    rows = exact_pair()
    ext = extraction(rows)
    snapshot = copy.deepcopy(ext)
    cid = save_claim(client, ext)
    g = analyze(client, ext)["groups"][0]
    res = act(client, cid, "approve", g["candidate_id"], acknowledge_missing=True)
    m = res.get_json()["decisions"][0]["merged"]
    # merged total equals the sum of source amounts — nothing added
    assert m["amount_total"] == "102.00"
    assert m["row_count"] == 2
    # the extraction snapshot is byte-identical after the merge
    claim = load_claim(client, cid)
    assert claim["extraction"] == snapshot
    assert len(claim["extraction"]["departments"][0]["items"]) == 2
    # merged is a separate object linking the source rows
    assert len(m["source_rows"]) == 2
    assert {r["sl_no"] for r in m["source_rows"]} == {"1", "2"}


# ---------------------------------------------------------------------------
# 11. Undo
# ---------------------------------------------------------------------------

def test_undo_restores_and_history_preserved(client):
    rows = exact_pair()
    ext = extraction(rows)
    cid = save_claim(client, ext)
    g = analyze(client, ext)["groups"][0]
    ok = act(client, cid, "approve", g["candidate_id"], acknowledge_missing=True)
    assert ok.status_code == 200
    res = act(client, cid, "undo", g["candidate_id"])
    assert res.status_code == 200
    d = res.get_json()["decisions"][0]
    assert d["status"] == "undone"
    assert d["decision"] == "approved"           # decision itself preserved
    assert [h["action"] for h in d["history"]] == ["approve", "undo"]
    assert d["merged"] is not None               # audit material retained
    # originals were never modified anywhere
    claim = load_claim(client, cid)
    items = claim["extraction"]["departments"][0]["items"]
    assert [i["qty"] for i in items] == ["2.00", "2.00"]
    assert [i["amount"] for i in items] == ["51.00", "51.00"]
    # undo twice -> refused (no state corruption)
    assert act(client, cid, "undo", g["candidate_id"]).status_code == 409
    # a new explicit approval works and appends history (never silent)
    again = act(client, cid, "approve", g["candidate_id"], acknowledge_missing=True)
    assert again.status_code == 200
    d2 = again.get_json()["decisions"][0]
    assert d2["status"] == "active"
    assert [h["action"] for h in d2["history"]] == ["approve", "undo", "approve"]


def test_reject_and_keep_separate_recorded(client):
    rows = exact_pair()
    ext = extraction(rows)
    cid = save_claim(client, ext)
    g = analyze(client, ext)["groups"][0]
    res = act(client, cid, "reject", g["candidate_id"], note="not a duplicate")
    assert res.status_code == 200
    d = res.get_json()["decisions"][0]
    assert d["decision"] == "rejected"
    assert d["history"][0]["action"] == "reject"
    assert d["history"][0]["note"] == "not a duplicate"
    # active merges cannot be replaced silently by a reject
    act(client, cid, "approve", g["candidate_id"], acknowledge_missing=True)
    res2 = act(client, cid, "reject", g["candidate_id"])
    assert res2.status_code == 409
    assert "undo" in res2.get_json()["error"]


# ---------------------------------------------------------------------------
# 12. Save / reopen
# ---------------------------------------------------------------------------

def test_save_reopen_preserves_decisions_and_history(client):
    rows = exact_pair()
    ext = extraction(rows)
    cid = save_claim(client, ext)
    g = analyze(client, ext)["groups"][0]
    act(client, cid, "approve", g["candidate_id"], acknowledge_missing=True)
    act(client, cid, "undo", g["candidate_id"])
    # second group -> rejected
    rows2 = exact_pair()
    for r in rows2:
        r["item_name"] = "SYNTHETIC TABLET 25MG"
        r["description_raw"] = ""
    ext2 = extraction(rows2)
    cid2 = save_claim(client, ext2)
    g2 = analyze(client, ext2)["groups"][0]
    act(client, cid2, "reject", g2["candidate_id"])

    # reopen: full decisions + history + merged audit come back
    reopened = load_claim(client, cid)
    assert len(reopened["duplicate_decisions"]) == 1
    d = reopened["duplicate_decisions"][0]
    assert d["candidate_id"] == g["candidate_id"]
    assert d["status"] == "undone"
    assert [h["action"] for h in d["history"]] == ["approve", "undo"]
    assert d["merged"]["amount_total"] == "102.00"
    assert d["original_rows"][0]["item_name"] == "SYNTHETIC INJECTION 500MG"
    # stored encrypted (Phase 2.1 storage)
    path = pathlib.Path(client.claims_base) / "cghs" / f"{cid}.json"
    raw = path.read_text(encoding="utf-8")
    assert '"__gcs_enc"' in raw and "SYNTHETIC INJECTION" not in raw

    # re-save roundtrip: decisions travel with the draft, an UNDONE merge is
    # never silently re-applied
    resave = client.post("/api/claims", json={
        "scheme": "cghs", "title": "resave", "patient": {},
        "portal_raw": "", "extraction": reopened["extraction"],
        "duplicate_decisions": reopened["duplicate_decisions"],
    })
    assert resave.status_code in (200, 201), resave.get_data(as_text=True)
    again = load_claim(client, resave.get_json()["claim_id"])
    d2 = again["duplicate_decisions"][0]
    assert d2["status"] == "undone"
    assert [h["action"] for h in d2["history"]] == ["approve", "undo"]
    assert d2["merged"]["amount_total"] == "102.00"


def test_save_refuses_merge_violating_safeguards(client):
    """An approved decision whose group is blocked must fail the save loudly."""
    rows = [
        item(item_name="SYNTHETIC DRUG 1GM INJECTION", sl_no="1"),
        item(item_name="SYNTHETIC DRUG 1.5GM INJECTION", sl_no="2",
             pmis_reference="200000007"),
    ]
    ext = extraction(rows)
    g = analyze(client, ext)["groups"][0]
    forged = [{
        "scheme": "cghs", "candidate_id": g["candidate_id"],
        "identity": {"base_name": g["base_name"]},
        "decision": "approved", "decided_at": "2026-12-11T00:00:00+00:00",
        "decided_by": "user", "original_rows": g["rows"], "note": "",
        "status": "active", "merged": None, "history": [],
    }]
    res = client.post("/api/claims", json={
        "scheme": "cghs", "title": "forged", "patient": {},
        "portal_raw": "", "extraction": ext,
        "duplicate_decisions": forged,
    })
    assert res.status_code == 400
    assert "identity safeguards" in res.get_json()["error"]


# ---------------------------------------------------------------------------
# 13. Composite `+` decomposition
# ---------------------------------------------------------------------------

def test_composite_plus_decomposition_never_splits_financials(client):
    rows = [
        item(item_name="COMPLETE BRONCHOSCOPY + BAL/BIOPSY/BRUSH",
             description_raw="COMPLETE BRONCHOSCOPY + BAL/BIOPSY/BRUSH (1674554 )",
             service_code="3012400", qty="1.00", unit_rate="9900.00",
             amount="9900.00", department="Non Invasive Procedure",
             sl_no="7", source_page=12),
    ]
    ext = extraction(rows, dept="Non Invasive Procedure")
    a = analyze(client, ext)
    assert a["stats"]["composites"] == 1
    c = a["composites"][0]
    assert c["kind"] == "multi_reference_line"
    assert c["code_parts"] == ["COMPLETE BRONCHOSCOPY",
                               "BAL/BIOPSY/BRUSH"]
    assert c["financial_split"] is False
    # the ONE billed line keeps its ONE qty and ONE amount
    assert c["qty"] == "1.00"
    assert c["amount"] == "9900.00"
    # extraction itself unchanged: still exactly one financial line item
    assert a["stats"]["items_total"] == 1
    assert ext["departments"][0]["items"][0]["amount"] == "9900.00"


def test_composite_reference_separator_decomposed(client):
    rows = [
        item(item_name="SYNTHETIC ENEMA (B.P.) ++",
             description_raw="SYNTHETIC ENEMA (B.P.) ++ ( HSN:30049099 ) (PMIS200000050 )",
             pmis_reference="200000050", qty="1.00", unit_rate="85.00",
             amount="85.00", sl_no="3"),
        item(item_name="SYNTHETIC ENEMA (B.P.) ++",
             description_raw="SYNTHETIC ENEMA (B.P.) ++ ( HSN:30049099 ) (PMIS200000051 )",
             pmis_reference="200000051", qty="1.00", unit_rate="85.00",
             amount="85.00", sl_no="4"),
    ]
    a = analyze(client, extraction(rows))
    assert a["stats"]["composites"] == 2
    c = a["composites"][0]
    assert c["kind"] == "reference_separator"    # '++' is a separator, not a split
    assert c["code_parts"] == ["SYNTHETIC ENEMA (B.P.)"]
    assert c["financial_split"] is False
    assert c["amount"] == "85.00"
    # the two rows are still normal duplicate candidates
    assert a["stats"]["groups_total"] == 1


# ---------------------------------------------------------------------------
# Missing evidence raises the review requirement (never proof of equivalence)
# ---------------------------------------------------------------------------

def test_missing_unit_requires_explicit_acknowledgement(client):
    rows = exact_pair(unit=None)
    for r in rows:
        r["unit"] = ""
    ext = extraction(rows)
    cid = save_claim(client, ext)
    g = analyze(client, ext)["groups"][0]
    assert g["confidence"] == "review"
    assert g["missing"].get("unit") == 2
    # approve without acknowledging -> 422, nothing recorded
    res = act(client, cid, "approve", g["candidate_id"])
    assert res.status_code == 422
    assert load_claim(client, cid)["duplicate_decisions"] == []
    # explicit acknowledgement -> approval recorded with review confidence
    res2 = act(client, cid, "approve", g["candidate_id"],
               acknowledge_missing=True)
    assert res2.status_code == 200
    d = res2.get_json()["decisions"][0]
    assert d["decision"] == "approved"
    assert d["identity"]["confidence"] == "review"
    assert d["merged"]["confidence"] == "review"


# ---------------------------------------------------------------------------
# Endpoint contract / determinism
# ---------------------------------------------------------------------------

def test_analyze_is_stateless_and_deterministic(client):
    ext = extraction(exact_pair())
    before = client.get("/api/claims?scheme=cghs").get_json()["claims"]
    a1 = analyze(client, ext)
    a2 = analyze(client, ext)
    assert a1 == a2                                   # deterministic rules
    # nothing was stored by the analysis itself
    after = client.get("/api/claims?scheme=cghs").get_json()["claims"]
    assert [c["claim_id"] for c in after] == [c["claim_id"] for c in before]


def test_analyze_endpoint_validation(client):
    assert client.post("/api/duplicates/analyze", json={}).status_code == 400
    assert client.post("/api/duplicates/analyze",
                       json={"extraction": []}).status_code == 400
    assert client.post("/api/claims/cghs/000000000000/duplicates",
                       json={"action": "approve",
                             "candidate_id": "x"}).status_code in (400, 404)
    assert client.post("/api/claims/cghs/000000000000/duplicates",
                       json={"action": "explode",
                             "candidate_id": "x"}).status_code == 400
