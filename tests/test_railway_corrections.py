"""Phase 9.5 Section D focused tests 12–16 — Railway corrections, void,
duplicate merges and custom codes:

  12  corrections require a reason and keep original + corrected values
  13  void requires a reason and keeps the row as evidence (not deleted)
  14  duplicate rows merge ONLY after explicit approval (blocked pairs
      never merge, nothing is auto-merged)
  15  custom codes need an explicitly entered rate — no invented defaults
  16  corrections / voids / manual items round-trip on the claim and the
      effective view never mutates the extraction evidence

SYNTHETIC extraction payloads only — no patient PDFs, no production
Railway rates, no invented portal data.
"""
from __future__ import annotations

import json
import os
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app import railway_workflow
from app.server import AppContext, create_server
from app.storage import ClaimStore

_dumps = json.dumps


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    base = tmp_path_factory.mktemp("p95-rw-workflow")
    os.environ["GOVCLAIM_CUSTOM_CODES_PATH"] = str(
        base / "railway_custom_codes.json")
    os.environ["GOVCLAIM_LOCAL_RATES_PATH"] = str(base / "local_rates.json")
    os.environ["GOVCLAIM_SETTINGS_PATH"] = str(base / "settings.json")
    ctx = AppContext()
    ctx.store = ClaimStore(base_dir=base / "claims")
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{srv.server_address[1]}"

    def request(method, path, body=None):
        data = _dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if data else {}
        req = urllib.request.Request(base_url + path, data=data,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode() or "{}")

    yield request
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)
    for key in ("GOVCLAIM_CUSTOM_CODES_PATH", "GOVCLAIM_LOCAL_RATES_PATH",
                "GOVCLAIM_SETTINGS_PATH"):
        os.environ.pop(key, None)


# ---------------------------------------------------------------------------
# SYNTHETIC fixtures
# ---------------------------------------------------------------------------
def rw_item(**kw):
    base = {
        "department": "IP Pharmacy", "section": "payer", "sl_no": "1",
        "service_code": "SYNRW1", "description_raw": "",
        "item_name": "", "hsn": "30049099",
        "pmis_reference": "300000001", "alias_parts": [],
        "qty": "1.00", "unit": "each", "unit_rate": "10.00",
        "amount": "10.00", "source_page": 3,
    }
    base.update(kw)
    if not base["description_raw"]:
        base["description_raw"] = (base["item_name"]
                                   + " ( HSN:30049099 ) (PMIS"
                                   + base["pmis_reference"] + " )")
    return base


def rw_extraction(items, dept="IP Pharmacy", section="payer"):
    return {
        "source": {"filename": "SYNTHETIC-RAILWAY.pdf",
                   "sha256": "0" * 64, "pages": 4, "scheme": "railway"},
        "departments": [{"name": dept, "section": section, "pages": [3],
                         "printed_subtotals": [],
                         "printed_dept_total": None,
                         "computed_total": "0.00", "items": items}],
        "stats": {"department_count": 1, "item_count": len(items)},
        "warnings": [],
    }


def save_rw(env, extraction, **extra):
    payload = {
        "scheme": "railway", "title": "Phase 9.5 synthetic",
        "patient": {"patient_name": "SYNTHETIC RAILWAY PATIENT",
                    "uhid": "SYN-RW-1"},
        "bill": {"bill_number": "SYN-BILL-1"},
        "extraction": extraction,
    }
    payload.update(extra)
    status, body = env("POST", "/api/claims", payload)
    assert status in (200, 201), body
    return body["claim_id"]


def load_rw(env, claim_id):
    status, body = env("GET", f"/api/claims/railway/{claim_id}")
    assert status == 200, body
    return body


# -- test 12: corrections ---------------------------------------------------
def test_correction_requires_reason_and_keeps_original(env):
    ext = rw_extraction([rw_item(item_name="SYNTHETIC ROW", sl_no="1",
                                 amount="10.00")])
    claim_id = save_rw(env, ext)

    # reason is mandatory
    status, resp = env("POST", "/api/railway/workflow/correction", {
        "extraction": ext, "dept_index": 0, "item_index": 0,
        "changes": {"amount": "99.99"}, "reason": "   "})
    assert status == 400
    assert "reason" in resp["error"]

    # unknown fields are refused
    status, resp = env("POST", "/api/railway/workflow/correction", {
        "extraction": ext, "dept_index": 0, "item_index": 0,
        "changes": {"portal_text": "hacked"}, "reason": "try"})
    assert status == 400 and "unknown" in resp["error"]

    # approved correction keeps BOTH representations
    status, resp = env("POST", "/api/railway/workflow/correction", {
        "extraction": ext, "dept_index": 0, "item_index": 0,
        "changes": {"amount": "99.99", "rate": "99.99"},
        "reason": "operator-approved rate correction",
        "user": "test-user"})
    assert status == 201, resp
    rec = resp["correction"]
    assert rec["reason"] == "operator-approved rate correction"
    assert rec["user"] == "test-user"
    assert rec["changes"]["amount"]["original"] == "10.00"
    assert rec["changes"]["amount"]["new"] == "99.99"
    assert rec["changes"]["rate"]["original"] == "10.00"
    assert rec["changes"]["rate"]["new"] == "99.99"

    # the extraction evidence is NEVER rewritten
    claim = load_rw(env, claim_id)
    row = claim["extraction"]["departments"][0]["items"][0]
    assert row["amount"] == "10.00" and row["unit_rate"] == "10.00"


# -- test 13: void ----------------------------------------------------------
def test_void_keeps_row_as_evidence_with_mandatory_reason(env):
    ext = rw_extraction([rw_item(item_name="SYNTHETIC VOID ROW", sl_no="1",
                                 amount="55.00")])
    claim_id = save_rw(env, ext)

    status, resp = env("POST", "/api/railway/workflow/void", {
        "extraction": ext, "dept_index": 0, "item_index": 0, "reason": ""})
    assert status == 400 and "reason" in resp["error"]

    status, resp = env("POST", "/api/railway/workflow/void", {
        "extraction": ext, "dept_index": 0, "item_index": 0,
        "reason": "duplicate ward charge", "user": "test-user"})
    assert status == 201, resp
    rec = resp["void"]
    assert rec["status"] == "voided"
    assert rec["reason"] == "duplicate ward charge"
    assert rec["original_amount"] == "55.00"
    assert rec["item_name"] == "SYNTHETIC VOID ROW"

    # the row STAYS in the extraction as evidence — never deleted
    claim = load_rw(env, claim_id)
    rows = claim["extraction"]["departments"][0]["items"]
    assert len(rows) == 1 and rows[0]["item_name"] == "SYNTHETIC VOID ROW"


# -- test 14: duplicates merge only after approval --------------------------
def test_railway_duplicates_merge_only_when_approved(env):
    def pair(**kw):
        rows = []
        for i, pmis in enumerate(("300000001", "300000002"), start=1):
            row = dict(item_name="SYNTHETIC RAILWAY INJECTION 500MG",
                       sl_no=str(i), pmis_reference=pmis,
                       qty="1.00", unit_rate="100.00", amount="100.00")
            row.update(kw)
            rows.append(rw_item(**row))
        return rows

    # exact pair → one mergeable group, but NOTHING merges automatically
    ext = rw_extraction(pair())
    claim_id = save_rw(env, ext)
    status, analysis = env("POST", "/api/duplicates/analyze",
                           {"extraction": ext})
    assert status == 200 and analysis["stats"]["groups_total"] == 1
    group = analysis["groups"][0]
    assert group["confidence"] == "high" and group["mergeable"] is True
    claim = load_rw(env, claim_id)
    assert claim["duplicate_decisions"] == []        # no auto-merge

    # approval → recorded decision with summed quantities/amounts
    status, resp = env("POST",
                       f"/api/claims/railway/{claim_id}/duplicates",
                       {"action": "approve",
                        "candidate_id": group["candidate_id"]})
    assert status == 200, resp
    claim = load_rw(env, claim_id)
    assert len(claim["duplicate_decisions"]) == 1
    decision = claim["duplicate_decisions"][0]
    assert decision.get("merged") or decision.get("row_count") == 2

    # a blocked pair (different strengths) is refused even on approval
    blocked = rw_extraction([
        rw_item(item_name="SYNTHETIC RAILWAY DRUG 1GM INJECTION",
                sl_no="1"),
        rw_item(item_name="SYNTHETIC RAILWAY DRUG 1.5GM INJECTION",
                sl_no="2", pmis_reference="300000007",
                unit_rate="40.00", amount="40.00"),
    ])
    claim2 = save_rw(env, blocked)
    status, analysis2 = env("POST", "/api/duplicates/analyze",
                            {"extraction": blocked})
    g2 = analysis2["groups"][0]
    assert g2["mergeable"] is False
    status, resp = env("POST",
                       f"/api/claims/railway/{claim2}/duplicates",
                       {"action": "approve",
                        "candidate_id": g2["candidate_id"]})
    assert status == 409
    assert load_rw(env, claim2)["duplicate_decisions"] == []


# -- test 15: custom codes require an entered rate --------------------------
def test_railway_custom_codes_require_entered_rate(env):
    # missing rate → refused; no default is ever invented
    status, resp = env("POST", "/api/railway/custom-codes/add", {
        "code": "RW-X1", "description": "No rate given",
        "department": "IP Pharmacy", "payer_category": "payer",
        "qty": "1.00", "unit": "each", "amount": "",
        "reason": "should fail"})
    assert status == 400
    assert "rate" in resp["error"] or "amount" in resp["error"]

    # negative rate → refused
    status, resp = env("POST", "/api/railway/custom-codes/add", {
        "code": "RW-X2", "description": "Negative",
        "department": "IP Pharmacy", "payer_category": "payer",
        "qty": "1.00", "unit": "each", "rate": "-5", "amount": "-5",
        "reason": "should fail"})
    assert status == 400

    # valid entry stores the EXACT entered rate
    good = {"code": "RW-CODE-1", "description": "SYNTHETIC CUSTOM SUPPLY",
            "department": "IP Pharmacy", "payer_category": "payer",
            "qty": "1.00", "unit": "each", "rate": "45.50",
            "amount": "45.50", "reason": "operator-entered price",
            "approval": "approved"}
    status, resp = env("POST", "/api/railway/custom-codes/add", good)
    assert status == 201, resp
    assert resp["code"]["rate"] == "45.50"
    assert resp["code"]["rate_type"] == "fixed"

    # rate 0 = pass-through decision (not a fixed zero charge)
    zero = dict(good, code="RW-CODE-0", rate="0", amount="0")
    status, resp = env("POST", "/api/railway/custom-codes/add", zero)
    assert status == 201 and resp["code"]["rate_type"] == "pass_through"

    # re-adding the same code UPDATES one row with history (no dup rows)
    updated = dict(good, rate="47.00", amount="47.00")
    status, resp = env("POST", "/api/railway/custom-codes/add", updated)
    assert status == 201 and resp["code"]["rate"] == "47.00"
    status, listing = env("GET", "/api/railway/custom-codes")
    codes = [c["code"] for c in listing["codes"]]
    assert codes.count("RW-CODE-1") == 1
    row = next(c for c in listing["codes"] if c["code"] == "RW-CODE-1")
    assert len(row["history"]) >= 2               # add + update
    assert row["history"][-1]["rate"] == "47.00"


# -- test 16: round-trip + effective view ----------------------------------
def test_corrections_voids_manual_items_roundtrip(env):
    ext = rw_extraction([rw_item(item_name="SYNTHETIC ROW A", sl_no="1",
                                 amount="10.00")])
    status, resp = env("POST", "/api/railway/workflow/correction", {
        "extraction": ext, "dept_index": 0, "item_index": 0,
        "changes": {"amount": "25.00"}, "reason": "approved correction"})
    assert status == 201, resp
    correction = resp["correction"]
    status, resp = env("POST", "/api/railway/workflow/void", {
        "extraction": ext, "dept_index": 0, "item_index": 0,
        "reason": "ward already billed"})
    assert status == 201, resp
    void = resp["void"]
    manual = {"code": "RW-M1", "description": "SYNTHETIC MANUAL ROW",
              "department": "IP Pharmacy", "payer_category": "payer",
              "qty": "2.00", "unit": "each", "rate": "15.00",
              "amount": "30.00", "reason": "operator entry",
              "approval": "approved", "save_to_list": False}

    claim_id = save_rw(env, ext,
                       railway_corrections=[correction],
                       railway_voids=[void],
                       railway_manual_items=[manual])
    claim = load_rw(env, claim_id)
    assert claim["railway_corrections"][0]["correction_id"] \
        == correction["correction_id"]
    assert claim["railway_voids"][0]["void_id"] == void["void_id"]
    assert claim["railway_manual_items"][0]["code"] == "RW-M1"
    assert claim["railway_manual_items"][0]["amount"] == "30.00"

    # effective view applies the approved correction IN MEMORY only
    effective = railway_workflow.apply_corrections(ext, [correction])
    item = effective[(0, 0)]
    assert item["amount"] == "25.00"
    assert ext["departments"][0]["items"][0]["amount"] == "10.00"
