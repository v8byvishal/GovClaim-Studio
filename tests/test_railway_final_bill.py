"""Phase 9.5 Section D focused tests 11, 17, 18 — the internal final
Railway bill:

  11  generated directly from the hospital PDF extraction (no portal
      paste anywhere in the flow)
  17  uses approved corrections + approved duplicate merges + approved
      custom/manual code decisions; pending items block generation
  18  no double-counting: consolidated totals reconcile exactly

SYNTHETIC extraction payloads only — no patient PDFs, no production
Railway rates, no invented portal data.
"""
from __future__ import annotations

import base64
import io
import json
import os
import pathlib
import threading
import urllib.error
import urllib.request

import pdfplumber
import pytest

from app.server import AppContext, create_server
from app.storage import ClaimStore

_dumps = json.dumps
FINAL_LABEL = "FINAL \u2014 INTERNAL RAILWAY CONSOLIDATED BILL"


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    base = tmp_path_factory.mktemp("p95-final-rw")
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


def final_bill(env, claim_id):
    return env("POST",
               f"/api/claims/railway/{claim_id}/pdf/final-railway", {})


def pdf_text(resp):
    data = base64.b64decode(resp["pdf_base64"])
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        raw = "\n".join((p.extract_text() or "") for p in pdf.pages)
    # normalise wrapped lines so phrase checks survive table wrapping
    return " ".join(raw.split()), None


def dup_pair():
    rows = []
    for i, pmis in enumerate(("300000001", "300000002"), start=1):
        rows.append(rw_item(
            item_name="SYNTHETIC RAILWAY INJECTION 500MG",
            sl_no=str(i), pmis_reference=pmis,
            qty="1.00", unit_rate="100.00", amount="100.00"))
    return rows


# -- test 11: final bill straight from the hospital PDF --------------------
def test_final_bill_generated_directly_from_hospital_pdf(env):
    ext = {
        "source": {"filename": "SYNTHETIC-RAILWAY.pdf",
                   "sha256": "0" * 64, "pages": 4, "scheme": "railway"},
        "departments": [
            {"name": "IP Pharmacy", "section": "payer", "pages": [3],
             "printed_subtotals": [], "printed_dept_total": None,
             "computed_total": "0.00",
             "items": [rw_item(item_name="SYNTHETIC RAILWAY DRUG A",
                               sl_no="1", qty="2.00",
                               unit_rate="50.00", amount="100.00")]},
            {"name": "Ward Consumables", "section": "payer", "pages": [4],
             "printed_subtotals": [], "printed_dept_total": None,
             "computed_total": "0.00",
             "items": [rw_item(item_name="SYNTHETIC RAILWAY DRESSING B",
                               sl_no="1", service_code="SYNRW2",
                               pmis_reference="300000009", qty="1.00",
                               unit_rate="30.00", amount="30.00",
                               department="Ward Consumables")]},
        ],
        "stats": {"department_count": 2, "item_count": 2},
        "warnings": [],
    }
    # NOTE: no portal_raw anywhere — the Railway flow never takes one
    claim_id = save_rw(env, ext)
    status, claim = env("GET", f"/api/claims/railway/{claim_id}")
    assert status == 200 and claim["portal_paste"] is None

    status, resp = final_bill(env, claim_id)
    assert status == 200, resp
    assert resp["generated"] is True
    assert resp["label"] == FINAL_LABEL
    assert resp["official_format"] is False
    assert resp["pages"] >= 1

    text, _ = pdf_text(resp)
    assert FINAL_LABEL in text
    # patient block (value cell wraps around the label row in the grid)
    assert "Patient name" in text and "SYN-RW-1" in text
    assert "SYNTHETIC" in text and "PATIENT" in text
    assert "SYN-BILL-1" in text                         # bill block
    assert "IP Pharmacy" in text                        # dept-wise items
    assert "Ward Consumables" in text
    assert "SYNTHETIC RAILWAY DRUG A" in text
    assert "NOT an official Railway submission format" in text
    assert "no portal paste is used" in text.lower() or \
        "No Railway portal paste" in text
    # never claims the official submission format / draft watermark
    assert "DRAFT \u2014 RAILWAY FORMAT NOT VERIFIED" not in text
    assert resp["totals"]["consolidated_total"] == "130.00"


# -- test 17: approved inputs only ----------------------------------------
def test_final_bill_uses_approved_consolidated_items(env):
    ext = rw_extraction(dup_pair())
    claim_id = save_rw(env, ext)

    # duplicate suggestions exist but NOTHING is merged automatically
    status, analysis = env("POST", "/api/duplicates/analyze",
                           {"extraction": ext})
    assert status == 200 and analysis["stats"]["groups_total"] == 1
    cid = analysis["groups"][0]["candidate_id"]

    # unresolved duplicates block the final bill first
    status, resp = final_bill(env, claim_id)
    assert status == 409
    assert any(b["code"] == "unresolved_duplicate_candidates"
               for b in resp["blocking"])

    # explicit approval → merge participates in consolidation
    status, resp = env("POST",
                       f"/api/claims/railway/{claim_id}/duplicates",
                       {"action": "approve", "candidate_id": cid})
    assert status == 200, resp

    # approved manual item + saved Railway Custom Code (rate entered by
    # the operator — never invented)
    manual = {
        "code": "RW-CUSTOM-1", "description": "SYNTHETIC CUSTOM CHARGE",
        "department": "IP Pharmacy", "payer_category": "payer",
        "qty": "1.00", "unit": "each", "rate": "40.00",
        "amount": "40.00", "reason": "operator-approved custom code",
        "approval": "approved", "save_to_list": True,
    }
    status, resp = env("POST", "/api/railway/custom-codes/add", manual)
    assert status == 201, resp
    status, resp = env("GET", "/api/railway/custom-codes")
    assert any(c["code"] == "RW-CUSTOM-1" for c in resp["codes"])

    status, claim = env("GET", f"/api/claims/railway/{claim_id}")
    status, saved = env("POST", "/api/claims", dict(
        claim, railway_manual_items=[manual]))
    assert status in (200, 201), saved
    # a save creates the next draft record (UI follows the response id)
    claim_id = saved["claim_id"]

    status, resp = final_bill(env, claim_id)
    assert status == 200, resp
    text, _ = pdf_text(resp)
    assert "source rows 1, 2" in text                   # merged from rows 1+2
    assert "consolidated" in text
    assert "RW-CUSTOM-1" in text                        # approved code used
    # merge totals: 100.00 + 100.00 = 200.00, qty 1 + 1 = 2.00
    assert resp["totals"]["merged_total"] == "200.00"
    assert resp["totals"]["manual_total"] == "40.00"
    assert resp["totals"]["consolidated_total"] == "240.00"

    # a PENDING manual item blocks generation with an explicit reason
    pending = dict(manual, code="RW-CUSTOM-2", approval="pending",
                   save_to_list=False)
    claim2 = save_rw(env, rw_extraction([rw_item(
        item_name="SYNTHETIC ONLY ROW", sl_no="1")]),
        railway_manual_items=[pending])
    status, resp = final_bill(env, claim2)
    assert status == 409
    assert any(b["code"] == "manual_item_pending"
               for b in resp["blocking"])


# -- test 18: no double-counting ------------------------------------------
def test_final_bill_no_double_counting(env):
    ext = rw_extraction(dup_pair())
    claim_id = save_rw(env, ext)
    status, analysis = env("POST", "/api/duplicates/analyze",
                           {"extraction": ext})
    cid = analysis["groups"][0]["candidate_id"]
    status, resp = env("POST",
                       f"/api/claims/railway/{claim_id}/duplicates",
                       {"action": "approve", "candidate_id": cid})
    assert status == 200, resp

    status, resp = final_bill(env, claim_id)
    assert status == 200, resp
    totals = resp["totals"]
    # source total counted ONCE: 100.00 + 100.00
    assert totals["source_total"] == "200.00"
    assert totals["corrected_source_total"] == "200.00"
    # the merged group replaces its two source rows — never both
    assert totals["merged_total"] == "200.00"
    assert totals["lines_total"] == "0.00"
    assert totals["consolidated_total"] == "200.00"
    # arithmetic identity: lines + merged (+ manual 0) == consolidated
    from decimal import Decimal
    assert (Decimal(totals["lines_total"])
            + Decimal(totals["merged_total"])
            + Decimal(totals["manual_total"])) \
        == Decimal(totals["consolidated_total"])
    assert Decimal(totals["consolidated_total"]) \
        == Decimal(totals["corrected_source_total"])

    text, _ = pdf_text(resp)
    # the merged row appears exactly once (source rows linked, not
    # re-listed as separate billable lines)
    assert text.count("source rows 1, 2") == 1
    # qty is summed exactly (1.00 + 1.00)
    assert "2.00" in text
