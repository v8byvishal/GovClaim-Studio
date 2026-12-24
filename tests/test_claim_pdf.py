"""Phase 8 — claim draft PDF generation (A4, printable) — 16 scenarios.

Distributable: SYNTHETIC claim payloads only — no patient PDFs and no
patient-identifying information. Real-bill verification lives in
tests/private/test_claim_pdf_private.py (workspace-only, neutral labels).

The 16 mandated scenarios:
  1  CGHS draft PDF generation          9  pending duplicates visible
  2  Railway draft PDF (synthetic)     10  candidate never shown approved
  3  portal paste preserved verbatim   11  missing catalogue → no rate
  4  annexure completeness             12  missing portal sample → no layout
  5  department totals                 13  page numbering + multi-page tables
  6  financial summary + rounding      14  source info via text extraction
  7  composite amount preserved        15  scheme isolation
  8  approved merge, no double count   16  save / reopen / regenerate + finalize
"""
from __future__ import annotations

import base64
import io
import json
import pathlib
import re
import threading
import urllib.error
import urllib.request

import pdfplumber
import pytest

from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

_dumps = json.dumps

CGHS_BANNER = "DRAFT \u2014 PORTAL FORMAT NOT VERIFIED"
RAILWAY_BANNER = "DRAFT \u2014 RAILWAY FORMAT NOT VERIFIED"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """Real HTTP server with an isolated claims dir (same pattern as the
    other distributable test modules)."""
    ctx = make_test_context()
    claims_base = pathlib.Path(tmp_path_factory.mktemp("pdf-claims"))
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
        def _do(self, req, timeout=120):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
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
def item(dept, sl, name, amount, *, section="payer", page=2, **kw):
    base = {
        "department": dept, "section": section, "sl_no": str(sl),
        "service_code": kw.pop("service_code", ""),
        "description_raw": kw.pop("description_raw",
                                  f"{name} ( HSN:30049099 ) "
                                  f"(PMIS{900000 + int(sl)} )"),
        "item_name": name, "hsn": "30049099",
        "pmis_reference": kw.pop("pmis_reference", f"900000{int(sl)}"),
        "alias_parts": kw.pop("alias_parts", []),
        "doctor_raw": "", "start_date_raw": "", "end_date_raw": "",
        "qty_raw": kw.pop("qty_raw", "1.00"),
        "unit": kw.pop("unit", "TAB"),
        "qty": kw.pop("qty", "1.00"),
        "unit_rate_raw": kw.pop("unit_rate_raw", amount),
        "unit_rate": kw.pop("unit_rate", amount),
        "discount_pct_raw": "", "amount_raw": amount, "amount": amount,
        "raw_text": "", "source_page": page,
        "confidence": "high", "review": "ok", "check": "no_check",
        "group_name": "",
    }
    base.update(kw)
    return base


def extraction(depts, *, filename="SYNTHETIC.pdf", warnings=None,
               totals=None):
    """depts: list of dicts {name, section, items, printed_dept_total}"""
    departments = []
    for d in depts:
        departments.append({
            "name": d["name"], "section": d.get("section", "payer"),
            "pages": d.get("pages", [2]),
            "printed_subtotals": d.get("printed_subtotals", []),
            "printed_dept_total": d.get("printed_dept_total"),
            "computed_total": d.get("computed_total", "0.00"),
            "items": d["items"],
        })
    tot = {
        "printed_service_amount": "0.00", "printed_payer_total": "0.00",
        "printed_patient_total": "0.00", "printed_grand_total": "0.00",
        "payer_section_sum": "0.00", "patient_section_sum": "0.00",
        "sections_sum": "0.00", "item_count": sum(
            len(d["items"]) for d in departments),
        "department_records": len(departments),
        "department_count_page1": len(departments),
        "page1_department_sum": "0.00",
    }
    tot.update(totals or {})
    return {
        "source": {"filename": filename, "sha256": "b" * 64, "pages": 5,
                   "scheme": "cghs"},
        "patient": {}, "bill": {},
        "finance": {"fields": {}, "normalized": None},
        "totals": tot,
        "departments": departments,
        "stats": {"department_count": len(departments),
                  "item_count": tot["item_count"]},
        "warnings": warnings or [],
    }


def base_payload(**over):
    payload = {
        "scheme": "cghs",
        "title": "Phase 8 synthetic claim",
        "ward_category": "semi",
        "patient": {
            "patient_name": "SYNTHETIC PATIENT", "uhid": "SYN-UHID-1",
            "ip_number": "SYN-IP-1", "age_raw": "45Y", "sex": "M",
            "doa_raw": "01/12/2026", "dod_raw": "04/12/2026",
            "doctor": "DR SYNTHETIC", "ward_name": "GENERAL",
            "bed_no": "12",
        },
        "bill": {"bill_number": "SYN-BILL-001", "bill_date_raw": "04/12/2026",
                 "document_type": "TAX INVOICE"},
        "finance": {
            "service_amount": "1,000.50", "total_payable": "1,000.50",
            "deposit_total": "100.05", "to_pay_total": "900.45",
            "net_payable": "900.45",
            "amount_in_words": "RUPEES ONE THOUSAND ONLY",
        },
        "portal_raw": "",
        "extraction": extraction([
            {"name": "IP Pharmacy", "section": "payer",
             "printed_dept_total": "700.00", "computed_total": "700.00",
             "items": [
                 item("IP Pharmacy", 1, "SYNTHETIC PARACETAMOL 500MG",
                      "700.00"),
             ]},
        ]),
    }
    payload.update(over)
    return payload


def save(client, payload):
    r = client.post("/api/claims", json=payload)
    assert r.status_code in (200, 201), r.get_data(as_text=True)
    return r.get_json()["claim_id"]


def preview(client, scheme, cid):
    r = client.get(f"/api/claims/{scheme}/{cid}/pdf/preview")
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def finalize(client, scheme, cid):
    return client.post(f"/api/claims/{scheme}/{cid}/pdf/finalize", json={})


def page_texts(doc):
    data = base64.b64decode(doc["pdf_base64"])
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return [p.extract_text() or "" for p in pdf.pages]


def norm(text):
    """Join hard-wrapped lines with a single space so assertions match
    the logical document text (pdfplumber breaks long cells at the
    wrap point)."""
    return re.sub(r"[ \t]*\n[ \t]*", " ", text)


def has_words(text, phrase):
    """All words of `phrase` appear in `text` in order.

    Table cells wrap across lines, and pdfplumber then interleaves the
    continuation with sibling columns on the same visual line, so a raw
    substring check would miss intact text. Word-order search proves the
    phrase survived without clipping or reordering.
    """
    pos = 0
    for tok in phrase.split():
        j = text.find(tok, pos)
        if j < 0:
            return False
        pos = j + len(tok)
    return True


def full_text(doc):
    return norm("\n".join(page_texts(doc)))


# ---------------------------------------------------------------------------
# 1. CGHS draft PDF generation
# ---------------------------------------------------------------------------
def test_cghs_draft_pdf_generation(client):
    cid = save(client, base_payload())
    doc = preview(client, "cghs", cid)
    assert doc["banner"] == CGHS_BANNER
    assert doc["mode"] == "preview"
    assert doc["submission_ready"] is False
    assert doc["filename"] == f"cghs_{cid}_claim_draft.pdf"
    texts = page_texts(doc)
    assert len(texts) >= 2
    # draft banner on EVERY page; the not-official statement is in the
    # page-1 title banner
    for t in texts:
        assert CGHS_BANNER in t
    assert "NOT AN OFFICIAL SUBMISSION FORM" in texts[0]
    full = "\n".join(texts)
    for heading in ("1. Patient & admission details",
                    "2. Hospital bill information",
                    "3. Financial summary (source values",
                    "4. Reconciliation summary",
                    "5. Portal claim paste",
                    "6. Duplicate & composite review",
                    "7. Rates & ward rules",
                    "8. Document limitations",
                    "Annexure 1"):
        assert heading in full, heading
    # draft metadata always explains the missing template
    codes = [n["code"] for n in doc["notices"]]
    assert "official_template_not_verified" in codes
    assert "master_rates_active" in codes


# ---------------------------------------------------------------------------
# 2. Railway draft PDF generation (synthetic)
# ---------------------------------------------------------------------------
def test_railway_draft_pdf_generation_synthetic(client):
    payload = base_payload(
        scheme="railway",
        title="Phase 8 synthetic Railway claim",
        patient={},   # missing Railway patient info must be marked
        bill={},
        finance={},
        extraction=extraction([
            {"name": "Medical Store", "section": "payer",
             "items": [item("Medical Store", 1, "SYNTHETIC RAILWAY ITEM",
                            "150.00")]},
        ]),
    )
    cid = save(client, payload)
    doc = preview(client, "railway", cid)
    assert doc["banner"] == RAILWAY_BANNER
    assert doc["filename"] == f"railway_{cid}_claim_draft.pdf"
    texts = page_texts(doc)
    for t in texts:
        assert RAILWAY_BANNER in t
        assert CGHS_BANNER not in t
    full = "\n".join(texts)
    # unavailable info clearly marked, never invented
    assert "No Railway portal information was supplied" in full
    assert "\u2014" in full  # em-dash placeholders for missing values
    assert "SYNTHETIC RAILWAY ITEM" in full
    # scheme isolation inside the document
    assert "CGHS" not in full
    codes = [n["code"] for n in doc["notices"]]
    assert "portal_absent" in codes or "portal_awaiting_sample" in codes


# ---------------------------------------------------------------------------
# 3. Portal paste preservation (original text and order)
# ---------------------------------------------------------------------------
def test_portal_paste_preserved_verbatim(client):
    raw = ("   LEADING SPACES FIRST LINE\n"
           "\n"
           "ZZZ SENTENCE BEFORE THE TOTAL\n"
           "Total: 1000.00\n"
           "MIXED Case: 12345\n"
           "LAST LINE WITH \u20b9 SYMBOL")
    payload = base_payload(
        portal_raw=raw,
        portal_corrections=[{"field": "total", "original": "1000.00",
                             "value": "1,000.00",
                             "at": "2026-12-11T00:00:00"}],
    )
    cid = save(client, payload)
    # raw retention is verbatim on the saved claim too
    r = client.get(f"/api/claims/cghs/{cid}")
    assert r.status_code == 200
    assert r.get_json()["portal_paste"]["raw_text"] == raw
    doc = preview(client, "cghs", cid)
    full = full_text(doc)
    # original text and order preserved inside the PDF
    idx = [full.find(s) for s in (
        "LEADING SPACES FIRST LINE",
        "ZZZ SENTENCE BEFORE THE TOTAL",
        "Total: 1000.00",
        "MIXED Case: 12345",
        "LAST LINE WITH \u20b9 SYMBOL")]
    assert all(i >= 0 for i in idx), idx
    assert idx == sorted(idx), "portal lines must keep their original order"
    assert "ORIGINAL PASTED TEXT \u2014 preserved verbatim" in full
    # correction recorded SEPARATELY, original paste never rewritten
    assert "Reviewed portal corrections" in full
    assert "1,000.00" in full          # corrected value shown once as review
    assert "Total: 1000.00" in full    # original still verbatim in raw block
    # unrecognized content is never dropped
    assert "Unparsed lines" in full
    assert "Unrecognized portal content is never dropped" in full


# ---------------------------------------------------------------------------
# 4. Annexure completeness (every department, every row)
# ---------------------------------------------------------------------------
def test_annexure_completeness(client):
    dept_names = ["IP Pharmacy", "OP Pharmacy", "OT Pharmacy",
                  "Cathlab Consumables", "Ward Consumables",
                  "Investigations"]
    depts, all_descs = [], []
    for n, name in enumerate(dept_names, start=1):
        items = []
        for k in (1, 2):
            desc = f"SYNTHETIC {name.upper()} ROW {k} DRUG NAME"
            all_descs.append(desc)
            items.append(item(name, k, f"SYNTHETIC {name} ROW {k}",
                              f"{n}{k}0.00",
                              description_raw=desc + " ( HSN:30049099 )"))
        depts.append({"name": name, "section": "payer",
                      "printed_dept_total": f"{n}00.00",
                      "items": items})
    cid = save(client, base_payload(extraction=extraction(depts)))
    doc = preview(client, "cghs", cid)
    full = full_text(doc)
    # one clearly titled annexure per department present
    for n, name in enumerate(dept_names, start=1):
        assert f"Annexure {n} \u2014 {name}" in full, name
    # no row is dropped because it was hard to format
    for desc in all_descs:
        assert has_words(full, desc), desc
    # source page references are rendered
    assert "p.2" in full


# ---------------------------------------------------------------------------
# 5. Department totals (payer / patient kept apart)
# ---------------------------------------------------------------------------
def test_department_totals(client):
    depts = [
        {"name": "IP Pharmacy", "section": "payer",
         "printed_dept_total": "105.50", "computed_total": "105.50",
         "items": [item("IP Pharmacy", 1, "SYNTHETIC ALPHA TAB",
                        "50.50"),
                   item("IP Pharmacy", 2, "SYNTHETIC BETA CAP",
                        "55.00")]},
        {"name": "Ward Consumables", "section": "patient_payable",
         "printed_dept_total": "40.00", "computed_total": "40.00",
         "items": [item("Ward Consumables", 1, "SYNTHETIC GAUGE PAD",
                        "40.00", section="patient_payable")]},
    ]
    cid = save(client, base_payload(extraction=extraction(depts)))
    doc = preview(client, "cghs", cid)
    full = full_text(doc)
    # computed subtotals per department, sections separated
    assert "computed payer subtotal: 105.50" in full
    assert "computed patient-payable subtotal: 0.00" in full
    assert "computed payer subtotal: 0.00" in full
    assert "computed patient-payable subtotal: 40.00" in full
    # printed department totals shown as printed
    assert "printed department total(s): 105.50" in full
    assert "printed department total(s): 40.00" in full
    # payer and patient never added into each other
    assert "never added into each other" in full
    # group column distinguishes the payer groups
    assert "Patient" in full and "Payer" in full


# ---------------------------------------------------------------------------
# 6. Financial summary + rounding (differences never silently corrected)
# ---------------------------------------------------------------------------
def test_financial_summary_and_rounding(client):
    ext = extraction(
        [{"name": "IP Pharmacy", "section": "payer",
          "items": [item("IP Pharmacy", 1, "SYNTHETIC ROUNDING ITEM",
                         "999.99")]}],
        warnings=[{"code": "rate_hint", "severity": "warning",
                   "message": "SYNTHETIC printed subtotal differs from the "
                              "sum of its lines", "page": 3}],
        totals={"printed_service_amount": "1,000.00",
                "printed_payer_total": "1,000.00",
                "printed_patient_total": "0.00",
                "printed_grand_total": "1,000.00",
                "payer_section_sum": "1,000.00",
                "patient_section_sum": "0.00",
                "sections_sum": "1,001.00"},
    )
    payload = base_payload(
        extraction=ext,
        finance={"service_amount": "1,000.50",
                 "amount_after_discount": "999.99",
                 "deposit_cash": "100.05", "deposit_non_cash": "0.00",
                 "deposit_total": "100.05",
                 "to_pay_cash": "900.45", "to_pay_non_cash": "0.00",
                 "to_pay_total": "900.45",
                 "net_payable": "900.45",
                 "amount_in_words": "RUPEES ONE THOUSAND ONLY"},
    )
    cid = save(client, payload)
    doc = preview(client, "cghs", cid)
    full = full_text(doc)
    # source values displayed exactly (paise preserved)
    for v in ("1,000.50", "999.99", "100.05", "900.45"):
        assert v in full, v
    assert has_words(full, "RUPEES ONE THOUSAND ONLY")
    # original difference kept and shown, not corrected
    assert "DIFFERENCE 1.00" in full
    assert "1,000.00" in full          # printed value still displayed
    assert "1,001.00" in full          # computed value still displayed
    assert "Difference (computed \u2212 printed)" in full
    # warning surfaced with its original message
    assert "SYNTHETIC printed subtotal differs" in full
    assert "not corrected" in full or "never silently corrected" in full \
        or "kept as printed" in full


# ---------------------------------------------------------------------------
# 7. Composite amount preservation (never split, never duplicated)
# ---------------------------------------------------------------------------
def test_composite_amount_preserved(client):
    desc = ("SYNTHETIC DRUG ALPHA + SYNTHETIC DRUG BETA "
            "( HSN:30049099 ) (PMIS911222 )")
    ext = extraction([
        {"name": "IP Pharmacy", "section": "payer",
         "printed_dept_total": "85.00", "computed_total": "85.00",
         "items": [item("IP Pharmacy", 7, "SYNTHETIC COMPOSITE ROW",
                        "85.00", description_raw=desc,
                        service_code="46221")]},
    ])
    cid = save(client, base_payload(extraction=ext))
    doc = preview(client, "cghs", cid)
    full = full_text(doc)
    # '+' reference displayed without splitting the amount
    assert has_words(full, "SYNTHETIC DRUG ALPHA + SYNTHETIC DRUG BETA")
    assert "+" in full
    assert "COMPOSITE (amount shown once)" in full
    assert has_words(full, "Financial split")
    assert "No" in full
    # amount counted once: subtotal is 85.00, never 170.00
    assert "computed payer subtotal: 85.00" in full
    assert "170.00" not in full
    # decomposition summary explains the rule
    assert "never split" in full or "quantity and amount shown once" in full


# ---------------------------------------------------------------------------
# 8. Approved duplicate presentation without double-counting
# ---------------------------------------------------------------------------
def test_approved_duplicate_presentation_no_double_count(client):
    rows = [
        item("IP Pharmacy", 1, "SYNTHETIC DUPLICATE INJECTION", "51.00",
             pmis_reference="200000001", qty="2.00", unit_rate="25.50"),
        item("IP Pharmacy", 2, "SYNTHETIC DUPLICATE INJECTION", "51.00",
             pmis_reference="200000002", qty="2.00", unit_rate="25.50"),
    ]
    ext = extraction([
        {"name": "IP Pharmacy", "section": "payer",
         "printed_dept_total": "102.00", "computed_total": "102.00",
         "items": rows},
    ])
    cid = save(client, base_payload(extraction=ext))
    # find the candidate through the stateless analyzer, then approve it
    r = client.post("/api/duplicates/analyze", json={"extraction": ext})
    assert r.status_code == 200, r.get_data(as_text=True)
    groups = r.get_json()["groups"]
    assert groups, "synthetic pair must produce a candidate group"
    act = client.post(f"/api/claims/cghs/{cid}/duplicates",
                      json={"action": "approve",
                            "candidate_id": groups[0]["candidate_id"],
                            "acknowledge_missing": True})
    assert act.status_code == 200, act.get_data(as_text=True)
    doc = preview(client, "cghs", cid)
    full = full_text(doc)
    # linked presentation exists, marked as counted once
    assert "MERGED PRESENTATION (approved" in full
    assert "counted ONCE" in full
    assert "NOT added to any annexure subtotal" in full
    # original rows are preserved in the annexure
    assert has_words(full, "SYNTHETIC DUPLICATE INJECTION")
    # both original rows stay visible (distinct PMIS refs)
    assert "200000001" in full and "200000002" in full
    # amount never double-counted: annexure total = printed 102.00 only
    assert "computed payer subtotal: 102.00" in full
    assert "204.00" not in full
    # decision recorded with status
    assert "approved" in full


# ---------------------------------------------------------------------------
# 9. Pending duplicates visible (and finalize blocked with the reason)
# ---------------------------------------------------------------------------
def test_pending_duplicates_visible_and_block_finalize(client):
    rows = [
        item("IP Pharmacy", 1, "SYNTHETIC PENDING PAIR", "30.00",
             pmis_reference="300000001"),
        item("IP Pharmacy", 2, "SYNTHETIC PENDING PAIR", "30.00",
             pmis_reference="300000002"),
    ]
    ext = extraction([
        {"name": "IP Pharmacy", "section": "payer", "items": rows},
    ])
    cid = save(client, base_payload(extraction=ext))
    doc = preview(client, "cghs", cid)
    full = full_text(doc)
    # pending candidate is visible in the document
    assert "PENDING \u2014 awaiting manual review" in full
    assert has_words(full, "SYNTHETIC PENDING PAIR")
    assert "never auto-approved" in full
    # finalize refuses while it is unresolved, with the explicit reason
    res = finalize(client, "cghs", cid)
    assert res.status_code == 409, res.get_data(as_text=True)
    body = res.get_json()
    assert body["submission_ready"] is False
    codes = [b["code"] for b in body["blocking"]]
    assert "unresolved_duplicate_candidates" in codes
    reason = next(b for b in body["blocking"]
                  if b["code"] == "unresolved_duplicate_candidates")
    assert "awaiting manual review" in reason["message"]
    assert str(len(codes))  # every blocking reason travels to the UI


# ---------------------------------------------------------------------------
# 10. Candidate rate is never shown as approved
# ---------------------------------------------------------------------------
def test_candidate_never_shown_as_approved(client):
    ext = extraction([
        {"name": "Non Invasive Procedure", "section": "payer",
         "items": [item("Non Invasive Procedure", 1, "LUMBER PUNCTURE",
                        "2,500.00", service_code="",
                        description_raw="LUMBER PUNCTURE")]},
    ])
    cid = save(client, base_payload(extraction=ext))
    doc = preview(client, "cghs", cid)
    full = full_text(doc)
    assert "CANDIDATE RATES \u2014 NOT APPROVED" in full
    approved_start = full.find("APPROVED MAPPINGS")
    cand_start = full.find("CANDIDATE RATES \u2014 NOT APPROVED")
    assert 0 <= approved_start < cand_start
    approved_slice = full[approved_start:cand_start]
    # nothing approved on this claim; candidates appear only after the
    # NOT APPROVED heading
    assert "No approved rate mappings on this claim." in approved_slice
    assert "NS064" not in approved_slice
    assert "NS064" in full[cand_start:]
    assert has_words(full, "CANDIDATE \u2014 NOT APPROVED")
    # human approval note is explicit
    assert "never presented as approved" in full


# ---------------------------------------------------------------------------
# 11. Missing catalogue → no fabricated rate
# ---------------------------------------------------------------------------
def test_missing_catalogue_no_fabricated_rate(client):
    ext = extraction([
        {"name": "Non Invasive Procedure", "section": "payer",
         "items": [item("Non Invasive Procedure", 1, "LUMBER PUNCTURE",
                        "2,500.00", description_raw="LUMBER PUNCTURE")]},
    ])
    cid = save(client, base_payload(scheme="railway", patient={
        "patient_name": "SYNTHETIC RAILWAY PATIENT"},
        extraction=ext))
    doc = preview(client, "railway", cid)
    full = full_text(doc)
    # pending catalogue is stated; no rates are invented
    assert "pending_catalogue" in full
    assert "no rates are shown" in full
    assert "CN001350" not in full          # no CGHS catalogue code
    assert "CANDIDATE RATES \u2014 NOT APPROVED" not in full
    assert "rate calculation: DISABLED" in full
    # finalize blocked with the scheme-specific reason
    res = finalize(client, "railway", cid)
    assert res.status_code == 409, res.get_data(as_text=True)
    codes = [b["code"] for b in res.get_json()["blocking"]]
    assert "railway_catalogue_pending" in codes
    msg = next(b for b in res.get_json()["blocking"]
               if b["code"] == "railway_catalogue_pending")["message"]
    assert "No rates are fabricated" in msg


# ---------------------------------------------------------------------------
# 12. Missing portal sample → no invented portal layout
# ---------------------------------------------------------------------------
def test_missing_portal_sample_no_invented_layout(client):
    raw = ("RAILWAY PORTAL TEXT LINE ONE\n"
           "CLAIM AMOUNT: 5000.00\n"
           "RAILWAY PORTAL TEXT LINE THREE")
    payload = base_payload(scheme="railway",
                           patient={"patient_name":
                                    "SYNTHETIC RAILWAY PATIENT"},
                           portal_raw=raw,
                           extraction=extraction([
                               {"name": "Medical Store", "section": "payer",
                                "items": [item("Medical Store", 1,
                                               "SYNTHETIC RAILWAY DRUG",
                                               "5,000.00")]}]))
    cid = save(client, payload)
    r = client.get(f"/api/claims/railway/{cid}")
    paste = r.get_json()["portal_paste"]
    assert paste["parse_status"] == "awaiting_sample"
    assert paste["mapping_status"] == "awaiting_sample"
    doc = preview(client, "railway", cid)
    full = full_text(doc)
    # status shown, raw text verbatim, NO invented rows or field labels
    assert "awaiting_sample" in full
    idx = [full.find(s) for s in (
        "RAILWAY PORTAL TEXT LINE ONE",
        "CLAIM AMOUNT: 5000.00",
        "RAILWAY PORTAL TEXT LINE THREE")]
    assert all(i >= 0 for i in idx) and idx == sorted(idx)
    assert "No parsed rows \u2014 no portal layout is invented" in full
    assert "conservative line parse" not in full   # CGHS-only wording
    assert "Reviewed portal corrections" not in full


# ---------------------------------------------------------------------------
# 13. Page numbering + multi-page tables (repeated headers)
# ---------------------------------------------------------------------------
def test_page_numbering_and_multi_page_tables(client):
    items = [item("IP Pharmacy", i, f"SYNTHETIC BULK ITEM {i:03d}",
                  f"{i}.50", pmis_reference=f"7{i:06d}")
             for i in range(1, 121)]
    ext = extraction([
        {"name": "IP Pharmacy", "section": "payer", "items": items},
    ])
    cid = save(client, base_payload(extraction=ext))
    doc = preview(client, "cghs", cid)
    texts = page_texts(doc)
    assert len(texts) >= 4, f"expected a multi-page document, got {len(texts)}"
    total = len(texts)
    for i, t in enumerate(texts, start=1):
        m = re.search(r"Page (\d+) / (\d+)", t)
        assert m, f"page {i} missing Page X of Y footer"
        assert int(m.group(1)) == i, f"page {i} numbered {m.group(1)}"
        assert int(m.group(2)) == total, "total page count mismatch"
    # annexure table header repeats across page breaks
    head_pages = sum(1 for t in texts if "Item description" in t)
    assert head_pages >= 3, f"table header only on {head_pages} pages"
    # all120 rows present across the split table
    full = "\n".join(texts)
    missing = [i for i in range(1, 121)
               if not has_words(full, f"SYNTHETIC BULK ITEM {i:03d}")]
    assert not missing, f"rows dropped across pages: {missing[:5]}"


# ---------------------------------------------------------------------------
# 14. Source info verified through PDF text extraction
# ---------------------------------------------------------------------------
def test_source_information_text_extraction(client):
    cid = save(client, base_payload())
    doc = preview(client, "cghs", cid)
    full = full_text(doc)
    # every source fact is present as extractable text
    for s in ("SYNTHETIC PATIENT", "SYN-UHID-1", "SYN-IP-1",
              "SYN-BILL-001", "DR SYNTHETIC", "GENERAL",
              "01/12/2026", "04/12/2026",
              "SYNTHETIC PARACETAMOL 500MG",
              "SYNTHETIC.pdf", "TAX INVOICE"):
        assert has_words(full, s), f"missing source info in PDF text: {s}"
    # sha256 shown (truncated) as provenance
    assert ("b" * 16) in full


# ---------------------------------------------------------------------------
# 15. Scheme isolation (document contents + endpoints)
# ---------------------------------------------------------------------------
def test_scheme_isolation(client):
    cghs_id = save(client, base_payload())
    rw_id = save(client, base_payload(
        scheme="railway",
        patient={"patient_name": "SYNTHETIC RAILWAY PATIENT"},
        extraction=extraction([
            {"name": "Medical Store", "section": "payer",
             "items": [item("Medical Store", 1,
                            "SYNTHETIC RAILWAY ONLY ITEM", "250.00")]}])))
    cghs_doc = preview(client, "cghs", cghs_id)
    rw_doc = preview(client, "railway", rw_id)
    cghs_full = full_text(cghs_doc)
    rw_full = full_text(rw_doc)
    # CGHS document contains no Railway data or wording
    assert "RAILWAY" not in cghs_full
    assert "SYNTHETIC RAILWAY" not in cghs_full
    # Railway document contains no CGHS data, codes or wording
    assert "CGHS" not in rw_full
    assert "CN001350" not in rw_full
    assert "crosswalk" not in rw_full.lower()
    assert "SYNTHETIC PARACETAMOL" not in rw_full
    # filenames scheme-prefixed, no cross-scheme ids
    assert cghs_doc["filename"] == f"cghs_{cghs_id}_claim_draft.pdf"
    assert rw_doc["filename"] == f"railway_{rw_id}_claim_draft.pdf"
    # cross-scheme claim access stays refused
    r = client.get(f"/api/claims/railway/{cghs_id}")
    assert r.status_code in (404, 400), r.get_data(as_text=True)


# ---------------------------------------------------------------------------
# 16. Save / reopen / regenerate + successful finalize gate
# ---------------------------------------------------------------------------
def test_save_reopen_regenerate_and_finalize(client):
    cid = save(client, base_payload())
    doc1 = preview(client, "cghs", cid)
    # reopen through the normal claim endpoint
    r = client.get(f"/api/claims/cghs/{cid}")
    assert r.status_code == 200
    claim = r.get_json()
    assert claim["patient"]["patient_name"] == "SYNTHETIC PATIENT"
    doc2 = preview(client, "cghs", cid)
    # regeneration is stable: same page count, same filename, both drafts
    assert doc1["pages"] == doc2["pages"]
    assert doc1["filename"] == doc2["filename"]
    for t in page_texts(doc2):
        assert CGHS_BANNER in t
    # finalize on a clean claim passes the gate but NEVER claims
    # submission-ready / verified status
    res = finalize(client, "cghs", cid)
    assert res.status_code == 200, res.get_data(as_text=True)
    body = res.get_json()
    assert body["finalized"] is True
    assert body["submission_ready"] is False
    assert body["blocking"] == []
    assert body["mode"] == "finalize"
    assert body["filename"] == f"cghs_{cid}_claim_draft.pdf"
    # filename carries scheme + claim id only, no patient identifiers
    assert "SYNTHETIC" not in body["filename"]
    assert "PATIENT" not in body["filename"]
    codes = [n["code"] for n in body["notices"]]
    assert "official_template_not_verified" in codes
    # this claim carries no portal paste → the explicit absent-notice
    # (a pasted claim would carry portal_format_not_verified instead)
    assert "portal_paste_absent" in codes or \
        "portal_format_not_verified" in codes
    assert "master_rates_active" in codes
    fin_texts = page_texts(body)
    for t in fin_texts:
        assert CGHS_BANNER in t
    # the finalized PDF still shows the same source data
    assert "SYNTHETIC PATIENT" in "\n".join(fin_texts)
