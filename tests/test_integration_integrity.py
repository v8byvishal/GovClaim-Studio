"""Phase 9 — integration integrity: rate/ward pin (API level), financial
round-trip, security & persistence, and usability wiring.

Engine-level rate/ward rules (multipliers, non-procedure refusal,
unconfirmed base column) are asserted in tests/test_rate_matching.py
(Phase 5, unchanged); this module pins them through the HTTP API and
adds the Phase 9 mandates:

  §5  rate/ward integrity — API never calculates with an assumed column
  §6  financial integrity — save / reopen / PDF do not double-count
  §8  security & persistence — loopback bind, in-memory PDFs, encrypted
      scheme-separated storage, preserved corrections/approvals/history,
      Windows DPAPI path present but UNVERIFIED (cannot run Windows here)
  §10 usability — rename applied, neutral claim names, explained disabled
      actions, visible errors, no stale placeholder claims
"""
from __future__ import annotations

import base64
import inspect
import io
import json
import pathlib
import re
import threading
import urllib.error
import urllib.request
from decimal import Decimal

import pdfplumber
import pytest

import app.crypto
import app.server
from app.rates import BASE_RATE_COLUMN, WARD_MULTIPLIERS
from app.server import AppContext, DEFAULT_HOST, Handler, create_server
from app.storage import ClaimStore

_dumps = json.dumps

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")


class _Resp:
    def __init__(self, status, body: bytes):
        self.status_code = status
        self._body = body

    def get_json(self):
        return json.loads(self._body.decode("utf-8")) if self._body else {}

    def get_data(self, as_text=False):
        return self._body.decode("utf-8") if as_text else self._body


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    ctx = AppContext()
    claims_base = pathlib.Path(tmp_path_factory.mktemp("integ-claims"))
    ctx.store = ClaimStore(base_dir=claims_base)
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    class _Env:
        @staticmethod
        def post(path, payload, timeout=60):
            req = urllib.request.Request(
                base + path, data=_dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return _Resp(resp.status, resp.read())
            except urllib.error.HTTPError as exc:
                return _Resp(exc.code, exc.read())

        @staticmethod
        def get(path, timeout=120):
            req = urllib.request.Request(base + path, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return _Resp(resp.status, resp.read())
            except urllib.error.HTTPError as exc:
                return _Resp(exc.code, exc.read())

    # class-body attribute expressions cannot read enclosing function
    # locals — assign after the class statement instead.
    _Env.ctx = ctx
    _Env.store_base = claims_base

    yield _Env()
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


# ---------------------------------------------------------------------------
# shared synthetic builders (clearly synthetic — no patient content)
# ---------------------------------------------------------------------------

def _item(sl, name="SYNTHETIC INTEGRITY ITEM", amount="10.00"):
    return {
        "department": "IP Pharmacy", "section": "payer", "sl_no": str(sl),
        "service_code": "700001", "description_raw": "",
        "item_name": name, "hsn": "30049099",
        "pmis_reference": "400000001", "alias_parts": [], "doctor_raw": "",
        "start_date_raw": "", "end_date_raw": "", "qty_raw": "1.00",
        "unit": "TAB", "qty": "1.00", "unit_rate_raw": amount,
        "unit_rate": amount, "discount_pct_raw": "", "amount_raw": amount,
        "amount": amount, "raw_text": "", "source_page": 3,
        "confidence": "high", "review": "ok", "check": "no_check",
        "group_name": "",
    }


def _dup_pair():
    a = _item(1, name="SYNTHETIC DUPLICATE ITEM", amount="10.00")
    b = _item(2, name="SYNTHETIC DUPLICATE ITEM", amount="10.00")
    return [a, b]


def _extraction(items, *, warnings=None, totals=None, scheme="cghs",
                discrepancies=None):
    tot = {
        "printed_service_amount": "1,000.50",
        "printed_payer_total": "700.00", "printed_patient_total": "0.00",
        "printed_grand_total": "700.00", "payer_section_sum": "700.00",
        "patient_section_sum": "0.00", "sections_sum": "700.00",
        "item_count": len(items), "department_records": 1,
        "department_count_page1": 1, "page1_department_sum": "700.00",
    }
    tot.update(totals or {})
    return {
        "source": {"filename": "SYNTHETIC-INTEGRITY.pdf",
                   "sha256": "f" * 64, "pages": 5, "scheme": scheme},
        "patient": {"patient_name": {"value": "SYNTHETIC PATIENT",
                                     "raw": "SYNTHETIC PATIENT", "page": 1,
                                     "context": "", "confidence": "high",
                                     "review": False, "note": ""}},
        "bill": {"bill_number": {"value": "SYN-BILL-INT", "raw": "SYN-BILL-INT",
                                 "page": 1, "context": "",
                                 "confidence": "high", "review": False,
                                 "note": ""}},
        "finance": {
            "fields": {},
            "normalized": {
                "deposit_cash": "60.05", "deposit_non_cash": "40.00",
                "deposit_total": "100.05",
                "to_pay_cash": "600.45", "to_pay_non_cash": "300.00",
                "to_pay_total": "900.45",
                "service_amount": "1,000.50",
                "discrepancies": list(discrepancies or []),
            },
        },
        "totals": tot,
        "departments": [{
            "name": "IP Pharmacy", "section": "payer", "pages": [3],
            "printed_subtotals": [], "printed_dept_total": "700.00",
            "computed_total": "700.00", "items": items,
        }],
        "stats": {"department_count": 1, "item_count": len(items)},
        "warnings": warnings or [],
    }


def _payload(ext, **over):
    p = {
        "scheme": "cghs", "title": "Phase 9 integrity",
        "ward_category": "semi",
        "patient": {"patient_name": "SYNTHETIC PATIENT",
                    "uhid": "SYN-UHID-INTEG", "doctor": "DR SYNTHETIC"},
        "bill": {"bill_number": "SYN-BILL-INT"},
        "finance": {"service_amount": "1,000.50",
                    "deposit_cash": "60.05", "deposit_non_cash": "40.00",
                    "deposit_total": "100.05", "to_pay_total": "900.45",
                    "to_pay_cash": "600.45", "to_pay_non_cash": "300.00"},
        "portal_raw": "", "extraction": ext,
    }
    p.update(over)
    return p


def _save(env, payload):
    r = env.post("/api/claims", payload)
    assert r.status_code in (200, 201), r.get_data(as_text=True)
    return r.get_json()["claim_id"]


def _load(env, cid, scheme="cghs"):
    r = env.get(f"/api/claims/{scheme}/{cid}")
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def _pdf_text(doc):
    data = base64.b64decode(doc["pdf_base64"])
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return [p.extract_text() or "" for p in pdf.pages]


# ===========================================================================
# §5 — rate/ward integrity at the API level
# ===========================================================================

def test_api_rate_matching_never_calculates_with_assumed_column(env):
    """All three wards: production disabled, correct multiplier echoed,
    zero calculated amounts — the unconfirmed Semi-Private base-rate
    column is never assumed (no Non-NABH/NABH/Super-Speciality pick)."""
    assert BASE_RATE_COLUMN is None
    assert set(WARD_MULTIPLIERS) == {"general", "semi", "private"}
    assert str(WARD_MULTIPLIERS["general"]) == "1.10"
    assert str(WARD_MULTIPLIERS["semi"]) == "1.00"
    assert str(WARD_MULTIPLIERS["private"]) == "1.15"

    ext = _extraction([_item(1)])
    for ward, mult in (("general", "1.10"), ("semi", "1.00"),
                       ("private", "1.15")):
        r = env.post("/api/rates/match",
                     {"extraction": ext, "scheme": "cghs", "ward": ward})
        assert r.status_code == 200, r.get_data(as_text=True)
        data = r.get_json()
        assert data["production_enabled"] is False, ward
        assert data["base_rate_column"] is None, ward
        assert data["ward_multiplier"] == mult, ward
        assert data["stats"].get("ward_calculated", 0) == 0, ward
        assert data["stats"].get("pending_confirmation", 0) >= 0, ward
        for it in data["items"]:
            calc = it.get("calc") or {}
            assert calc.get("status") != "calculated", (ward, calc)
            assert calc.get("calculated_amount") in (None, ""), (ward, calc)
            # no rate column silently chosen
            assert calc.get("base_rate_column") is None, (ward, calc)


# ===========================================================================
# §6 — financial integrity: save / reopen / PDF without double-counting
# ===========================================================================

def test_finance_values_survive_save_reopen_and_pdf(env):
    ext = _extraction([_item(1)])
    cid = _save(env, _payload(ext))
    claim = _load(env, cid)

    # finance strings survive the round trip exactly (claim.finance is a
    # flat summary — money keys + discrepancies, no nested wrapper)
    fin = claim["finance"]
    assert fin["deposit_cash"] == "60.05"
    assert fin["deposit_non_cash"] == "40.00"
    assert fin["deposit_total"] == "100.05"
    assert fin["to_pay_total"] == "900.45"
    # integer-paise arithmetic: cash + non-cash == total
    assert (Decimal(fin["deposit_cash"].replace(",", ""))
            + Decimal(fin["deposit_non_cash"].replace(",", ""))
            == Decimal(fin["deposit_total"].replace(",", "")))
    # section sums stay separate and add up exactly once
    tot = claim["extraction"]["totals"]
    assert (Decimal(tot["payer_section_sum"].replace(",", ""))
            + Decimal(tot["patient_section_sum"].replace(",", ""))
            == Decimal(tot["sections_sum"].replace(",", "")))

    r = env.get(f"/api/claims/cghs/{cid}/pdf/preview")
    assert r.status_code == 200, r.get_data(as_text=True)
    pages = _pdf_text(r.get_json())
    joined = "\n".join(pages)
    # every original figure present …
    for value in ("100.05", "900.45", "700.00", "1,000.50"):
        assert value in joined, f"missing {value} in PDF"
    # … and no doubled variant anywhere (double-count would print these)
    assert "200.10" not in joined          # 2 x deposit_total
    assert "1,400.00" not in joined        # 2 x payer section sum
    assert "1,800.90" not in joined        # 2 x to_pay_total


def test_reopen_and_regenerate_are_idempotent(env):
    ext = _extraction([_item(1)])
    cid = _save(env, _payload(ext))

    first = _load(env, cid)
    second = _load(env, cid)
    assert first["extraction"]["totals"] == second["extraction"]["totals"]
    assert first["finance"] == second["finance"]
    assert first["extraction"]["departments"] == \
        second["extraction"]["departments"]

    r1 = env.get(f"/api/claims/cghs/{cid}/pdf/preview")
    r2 = env.get(f"/api/claims/cghs/{cid}/pdf/preview")
    assert r1.status_code == 200 and r2.status_code == 200
    t1, t2 = "\n".join(_pdf_text(r1.get_json())), \
        "\n".join(_pdf_text(r2.get_json()))
    grand = first["extraction"]["totals"]["printed_grand_total"]
    assert grand in t1 and grand in t2
    assert t1 == t2    # deterministic render — no cumulative state


def test_original_discrepancies_preserved_end_to_end(env):
    """Every warning/discrepancy captured at extraction is preserved
    through save and reopen, and the PDF shows it (nothing dropped)."""
    warning = {
        "code": "dept_total_mismatch",
        "message": ("SYNTHETIC preserved discrepancy: printed 700.00 vs "
                    "computed 690.00 (delta 10.00)."),
        "page": 3, "context": "Dept Total : 700.00",
        "details": {"printed": "700.00", "computed": "690.00",
                    "delta": "10.00"},
    }
    discrepancy = {
        "field": "dept_total_mismatch",
        "printed_a": "700.00", "printed_b": "690.00",
        "detail": ("SYNTHETIC preserved discrepancy: printed 700.00 vs "
                   "computed 690.00 (delta 10.00)."),
        "evidence": None,
    }
    ext = _extraction([_item(1)], warnings=[warning],
                      discrepancies=[discrepancy])
    cid = _save(env, _payload(ext))
    claim = _load(env, cid)
    # data-level preservation: warnings and finance discrepancies intact
    # (discrepancies travel inside the extraction's normalized summary)
    assert claim["extraction"]["warnings"] == [warning]
    assert claim["extraction"]["finance"]["normalized"]["discrepancies"] \
        == [discrepancy]

    r = env.get(f"/api/claims/cghs/{cid}/pdf/preview")
    assert r.status_code == 200, r.get_data(as_text=True)
    joined = "\n".join(_pdf_text(r.get_json()))
    assert "SYNTHETIC preserved discrepancy" in joined


# ===========================================================================
# §8 — security & persistence
# ===========================================================================

def test_default_bind_is_loopback_only():
    assert DEFAULT_HOST == "127.0.0.1"
    srv = create_server(port=0)
    try:
        host = srv.server_address[0]
        assert host in ("127.0.0.1", "::1"), host
    finally:
        srv.server_close()


def test_extract_processes_uploads_in_memory_only(env, tmp_path_factory):
    """POST /api/extract never writes the uploaded PDF to disk: the
    handler uses io.BytesIO only, and a before/after file snapshot of
    every plausible write location shows no new files."""
    src = inspect.getsource(Handler._handle_extract)
    assert "BytesIO" in src
    assert ".write(" not in src
    assert "tempfile" not in src.lower()
    assert "open(" not in src

    def snapshot(roots):
        out = set()
        for root in roots:
            if not root.exists():
                continue
            for p in root.rglob("*"):
                if p.is_file():
                    out.add(str(p))
        return out

    roots = [ROOT / "data", env.store_base]
    before = snapshot(roots)

    pdf_bytes = base64.b64encode(b"%PDF-1.4 synthetic").decode("ascii")
    env.post("/api/extract", {"scheme": "cghs",
                              "filename": "memory-only.pdf",
                              "data": pdf_bytes})   # 400 (fake PDF) is fine
    after = snapshot(roots)
    assert after == before, f"extract wrote files: {after - before}"


def test_claims_encrypted_at_rest_and_scheme_separated(env):
    cghs_id = _save(env, _payload(_extraction([_item(1)])))
    rw_id = _save(env, _payload(
        _extraction([_item(1)], scheme="railway"),
        scheme="railway", title="Phase 9 integ railway"))

    cghs_file = env.store_base / "cghs" / f"{cghs_id}.json"
    rw_file = env.store_base / "railway" / f"{rw_id}.json"
    assert cghs_file.is_file(), "CGHS claim not in its own scheme dir"
    assert rw_file.is_file(), "Railway claim not in its own scheme dir"
    # scheme separation: no cross-placed files
    assert not (env.store_base / "cghs" / f"{rw_id}.json").exists()
    assert not (env.store_base / "railway" / f"{cghs_id}.json").exists()

    for path in (cghs_file, rw_file):
        raw = path.read_text(encoding="utf-8")
        envelope = json.loads(raw)
        assert envelope.get("__gcs_enc") == 1, "claim not encrypted envelope"
        # no plaintext patient identifiers inside the stored ciphertext
        assert "SYNTHETIC PATIENT" not in raw
        assert "patient_name" not in raw
        assert "SYNTHETIC RAILWAY PATIENT" not in raw

    # both still decrypt and load through the API
    assert _load(env, cghs_id)["patient"]["patient_name"] \
        == "SYNTHETIC PATIENT"
    assert _load(env, rw_id, scheme="railway")["scheme"] == "railway"


def test_save_reopen_preserves_corrections_approvals_history(env):
    ext = _extraction(_dup_pair())
    corrections = [{"field": "doctor", "original": "DR SYNTHETIC",
                    "value": "DR SYNTHETIC [PHASE9 REVIEWED]"}]
    cid = _save(env, _payload(ext, corrections=corrections))

    # duplicate approval on the saved claim
    r = env.post("/api/duplicates/analyze", {"extraction": ext})
    assert r.status_code == 200, r.get_data(as_text=True)
    groups = r.get_json()["groups"]
    assert groups, "synthetic pair must group"
    r = env.post(f"/api/claims/cghs/{cid}/duplicates",
                 {"action": "approve",
                  "candidate_id": groups[0]["candidate_id"],
                  "acknowledge_missing": True})
    assert r.status_code == 200, r.get_data(as_text=True)

    claim = _load(env, cid)
    assert claim["corrections"] == corrections
    assert [d["status"] for d in claim["duplicate_decisions"]] == ["active"]
    assert [h["action"] for h in
            claim["duplicate_decisions"][0]["history"]] == ["approve"]

    # undo, then reopen: history is two entries, corrections untouched
    r = env.post(f"/api/claims/cghs/{cid}/duplicates",
                 {"action": "undo",
                  "candidate_id": groups[0]["candidate_id"]})
    assert r.status_code == 200, r.get_data(as_text=True)
    claim = _load(env, cid)
    assert claim["corrections"] == corrections
    assert [h["action"] for h in
            claim["duplicate_decisions"][0]["history"]] == ["approve", "undo"]
    assert claim["duplicate_decisions"][0]["status"] == "undone"


def test_windows_dpapi_code_path_present_but_runtime_unverified():
    """The Windows DPAPI branch exists in source — but this suite runs on
    Linux, so Windows key handling remains UNVERIFIED until executed on
    Windows. The test pins code presence only; it never claims a Windows
    runtime result (see PHASE_9_REPORT.md)."""
    src = inspect.getsource(app.crypto)
    assert "ctypes" in src
    assert re.search(r"CryptUnprotectData|CryptProtectData|dpapi|crypt32",
                     src, re.IGNORECASE), "Windows DPAPI branch missing"


# ===========================================================================
# §10 — usability wiring (static source checks; no browser automation
# available in this environment — reported honestly in PHASE_9_REPORT)
# ===========================================================================

def test_four_nav_sections_and_single_scheme_active():
    for screen in ("cghs", "railway", "saved", "settings"):
        assert f'id="page-{screen}"' in HTML, screen
    nav = set(re.findall(r'<button class="nav-btn[^"]*" data-page="(\w+)"',
                         HTML))
    assert nav == {"cghs", "railway", "saved", "settings"}, nav
    active = re.findall(r'<section class="[^"]*active[^"]*" id="page-(\w+)"',
                        HTML)
    assert active == ["cghs"], active          # never two scheme screens


def test_finalize_label_is_draft_only():
    assert HTML.count("Finalize Draft PDF") == 2
    assert "Finalize Claim PDF" not in HTML
    assert HTML.count("Preview Draft PDF") == 2


def test_saved_claim_names_neutral():
    """Saved-list rows and default titles never expose patient names."""
    assert "bits=c.title||'(untitled draft)'" in HTML
    assert "patient.patient_name||bill" not in HTML
    assert "pick('patient').patient_name ||" not in HTML
    assert "c.patient_name,c.bill_number" not in HTML


def test_disabled_actions_explain_themselves():
    # rate workbench: commit disabled until pending rows exist, labelled
    assert "Commit import — pending only" in HTML
    # Railway import: commit gated behind a preview, helper says so
    assert "import preview required" in HTML
    assert "No import preview yet" in HTML
    # production calculation disabled with a full explanation
    assert ("Production calculation is disabled until the Semi-Private "
            "base-rate column is explicitly confirmed" in HTML)


def test_errors_visible_and_placeholders_removed():
    # failure paths surface to the user (toast / feedback, not swallowed)
    for marker in ("Save failed", "Preview failed", "Finalize failed"):
        assert marker in HTML, marker
    # stale/false placeholder copy is gone
    assert "backend is not connected" not in HTML
    assert "Encrypted claim saving will be connected" not in HTML
    assert "Pending" not in HTML.split("PDF renderer")[1][:200]
    # dept tabs without an extraction give an accurate next step
    assert "No extraction loaded yet — upload a hospital PDF" in HTML
