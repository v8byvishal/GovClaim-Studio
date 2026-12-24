"""Phase 9 — CGHS end-to-end workflow over the FIVE REAL private bills.

WORKSPACE-ONLY (tests/private/): never packaged into the distributable
ZIP. The bill PDFs are the hospital's own documents supplied in
PROJECT_INPUT_AUDIT.

HONESTY NOTES
  * The portal paste used here is CLEARLY LABELLED SYNTHETIC — no real
    CGHS portal sample exists for this project, so nothing in this file
    verifies the real CGHS portal parser (mapping_status stays
    awaiting_sample by construction).
  * Duplicate/rate/PDF steps run against each real extraction exactly as
    the UI would drive them, through the HTTP API only.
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
from decimal import Decimal

import pdfplumber
import pytest

from app.server import AppContext, create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

ROOT = pathlib.Path(__file__).resolve().parents[2]
BILL_ORDER = ["35394.pdf", "39538(1).pdf", "43252.pdf", "43514.pdf",
              "44061.pdf"]
BILLS = [ROOT / name for name in BILL_ORDER]

CGHS_BANNER = "DRAFT \u2014 PORTAL FORMAT NOT VERIFIED"
SYNTHETIC_PASTE_HEAD = (
    "SYNTHETIC CGHS PORTAL PASTE - NOT A REAL CGHS PORTAL SAMPLE\n")

_dumps = json.dumps


class _Resp:
    def __init__(self, status, body: bytes):
        self.status_code = status
        self._body = body

    def get_json(self):
        return json.loads(self._body.decode("utf-8")) if self._body else {}

    def get_data(self, as_text=False):
        return self._body.decode("utf-8") if as_text else self._body


def _start(ctx):
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, thread


class _Client:
    def __init__(self, base):
        self.base = base

    def _do(self, req, timeout=180):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return _Resp(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            return _Resp(exc.code, exc.read())

    def post(self, path, payload=None):
        data = _dumps(payload).encode("utf-8") if payload is not None else b""
        req = urllib.request.Request(
            self.base + path, data=data,
            headers={"Content-Type": "application/json", **auth_headers(base)}, method="POST")
        return self._do(req)

    def get(self, path):
        return self._do(urllib.request.Request(self.base + path, method="GET", headers=auth_headers(self.base)))


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    ctx = make_test_context()
    claims_base = pathlib.Path(tmp_path_factory.mktemp("private-cghs"))
    ctx.store = ClaimStore(base_dir=claims_base)
    srv, thread = _start(ctx)

    class _Env:
        @staticmethod
        def restart():
            """Application restart: fresh context + server, same store."""
            ctx2 = make_test_context()
            ctx2.store = ClaimStore(base_dir=claims_base)
            srv2, th2 = _start(ctx2)
            return _Restarted(_Client(f"http://127.0.0.1:"
                                      f"{srv2.server_address[1]}"),
                              srv2, th2)

    class _Restarted:
        def __init__(self, client, srv, thread):
            self.client = client
            self._srv = srv
            self._thread = thread

        def close(self):
            self._srv.shutdown()
            self._srv.server_close()
            self._thread.join(timeout=5)

    # class-body attribute expressions cannot read enclosing function
    # locals — assign after the class statement instead.
    _Env.store_base = claims_base
    _Env.client = _Client(f"http://127.0.0.1:{srv.server_address[1]}")

    yield _Env()
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


def _extract(client, pdf_bytes, filename):
    r = client.post("/api/extract", {
        "scheme": "cghs", "filename": filename,
        "data": base64.b64encode(pdf_bytes).decode("ascii")})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def _save(client, payload):
    r = client.post("/api/claims", payload)
    assert r.status_code in (200, 201), r.get_data(as_text=True)
    return r.get_json()["claim_id"]


def _load(client, cid, scheme="cghs"):
    r = client.get(f"/api/claims/{scheme}/{cid}")
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def _pdf_pages(doc):
    data = base64.b64decode(doc["pdf_base64"])
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return [p.extract_text() or "" for p in pdf.pages]


def _norm(text: str) -> str:
    return re.sub(r"[ \t]*\n[ \t]*", " ", text)


def _has_words(text: str, phrase: str) -> bool:
    """All words of `phrase` appear in `text` in order.

    Table cells wrap and pdfplumber interleaves continuations with
    sibling columns, so substring checks miss intact text (Phase 8
    pattern).
    """
    pos = 0
    for tok in phrase.split():
        j = text.find(tok, pos)
        if j < 0:
            return False
        pos = j + len(tok)
    return True


def _paise(s: str) -> Decimal:
    return Decimal(str(s).replace(",", ""))


# ===========================================================================
# The 18-step CGHS workflow, parameterized over all five real bills
# ===========================================================================

@pytest.mark.parametrize("bill_path", BILLS, ids=BILL_ORDER)
def test_cghs_end_to_end_workflow(env, bill_path):
    if not bill_path.is_file():
        pytest.skip(f"private source PDF unavailable: {bill_path.name}")
    pdf_bytes = bill_path.read_bytes()
    filename = bill_path.name

    # --- steps 2-4: upload + extract (server-side, as the UI does) ------
    ext = _extract(env.client, pdf_bytes, filename)
    assert ext["source"]["filename"] == filename
    patient = ext["patient"]
    assert patient.get("patient_name", {}).get("value"), "no patient name"
    assert ext["bill"].get("bill_number", {}).get("value"), "no bill number"
    assert ext["stats"]["item_count"] > 50, ext["stats"]

    # --- step 5: financial review --------------------------------------
    norm = ext["finance"]["normalized"]
    assert norm is not None, "finance summary missing on real bill"
    assert isinstance(norm.get("discrepancies"), list)
    totals = ext["totals"]
    assert totals.get("printed_grand_total"), totals
    # section sums add up exactly once (no double-count at source)
    assert (_paise(totals["payer_section_sum"])
            + _paise(totals["patient_section_sum"])
            == _paise(totals["sections_sum"]))
    if norm.get("deposit_total") and norm.get("deposit_cash") \
            and norm.get("deposit_non_cash"):
        assert (_paise(norm["deposit_cash"])
                + _paise(norm["deposit_non_cash"])
                == _paise(norm["deposit_total"]))

    # --- step 6: department-wise review --------------------------------
    depts = ext["departments"]
    assert len(depts) >= 2, "real bill must have several departments"
    item_sum = sum(len(d["items"]) for d in depts)
    assert item_sum == ext["stats"]["item_count"]
    sections = {d["section"] for d in depts}
    assert "patient_payable" in sections and "payer" in sections

    # --- step 7: correct a field, preserve original evidence -----------
    field = next((f for f in ("doctor", "ward_name", "uhid", "speciality")
                  if patient.get(f, {}).get("value")), None)
    assert field, "no correctable header field found"
    original = patient[field]["value"]
    corrected = original + " [PHASE9 REVIEWED]"
    corrections = [{"field": field, "original": original,
                    "value": corrected}]

    # --- step 8: clearly labelled SYNTHETIC portal paste ---------------
    bill_no = ext["bill"]["bill_number"]["value"]
    portal_raw = (SYNTHETIC_PASTE_HEAD
                  + f"Bill No : {bill_no}\n"
                  + "SYNTHETIC ROW | 1,234.56 | NOT A REAL PORTAL ROW")

    # --- steps 9-10: parse/review + save -------------------------------
    cid = _save(env.client, {
        "scheme": "cghs", "title": "Phase 9 private E2E",
        "ward_category": "semi",
        "patient": {"patient_name": patient["patient_name"]["value"]},
        "bill": {"bill_number": bill_no},
        "finance": {"deposit_total": norm.get("deposit_total") or "",
                    "to_pay_total": norm.get("to_pay_total") or ""},
        "portal_raw": portal_raw, "extraction": ext,
        "corrections": corrections,
    })

    claim = _load(env.client, cid)
    paste = claim["portal_paste"]
    assert paste["scheme"] == "cghs"
    assert paste["raw_text"] == portal_raw            # byte-exact
    assert paste["mapping_status"] == "awaiting_sample"   # never "verified"
    assert paste["parse_status"] in ("parsed", "no_rows")
    # correction recorded; original extraction evidence untouched
    assert claim["corrections"], claim["corrections"]
    assert claim["corrections"][0]["field"] == field
    assert claim["corrections"][0]["original"] == original
    assert claim["corrections"][0]["value"] == corrected
    assert claim["extraction"]["patient"][field]["value"] == original

    # cross-scheme read of this CGHS claim is refused
    assert env.client.get(
        f"/api/claims/railway/{cid}").status_code == 404

    # --- step 11: server restart, reopen -------------------------------
    env2 = env.restart()
    try:
        reopened = _load(env2.client, cid)
    finally:
        env2.close()

    assert reopened["portal_paste"]["raw_text"] == portal_raw
    assert reopened["corrections"] == claim["corrections"]
    assert reopened["extraction"]["stats"] == claim["extraction"]["stats"]
    assert reopened["extraction"]["totals"] == claim["extraction"]["totals"]
    assert reopened["finance"] == claim["finance"]
    assert reopened["extraction"]["warnings"] == claim["extraction"]["warnings"]
    assert reopened["source_conflicts"] == claim["source_conflicts"]
    assert reopened["extraction"]["patient"][field]["value"] == original

    # --- step 12: duplicate review -------------------------------------
    r = env.client.post("/api/duplicates/analyze",
                        {"extraction": reopened["extraction"]})
    assert r.status_code == 200, r.get_data(as_text=True)
    analysis = r.get_json()
    assert analysis["stats"]["groups_total"] >= 1, \
        "real bills carry unresolved duplicate candidates"
    group = analysis["groups"][0]

    # --- step 13: approve a merge, then undo ---------------------------
    r = env.client.post(f"/api/claims/cghs/{cid}/duplicates",
                        {"action": "approve",
                         "candidate_id": group["candidate_id"],
                         "acknowledge_missing": True})
    assert r.status_code == 200, r.get_data(as_text=True)
    decision = r.get_json()["decisions"][0]
    assert decision["status"] == "active", decision
    assert decision["decision"] == "approved", decision

    r = env.client.post(f"/api/claims/cghs/{cid}/duplicates",
                        {"action": "undo",
                         "candidate_id": group["candidate_id"]})
    assert r.status_code == 200, r.get_data(as_text=True)
    undone = r.get_json()["decisions"][0]
    assert undone["status"] == "undone", undone
    assert [h["action"] for h in undone["history"]] == ["approve", "undo"]

    claim = _load(env.client, cid)
    stored = claim["duplicate_decisions"][0]
    assert [h["action"] for h in stored["history"]] == ["approve", "undo"]
    assert stored["status"] == "undone"
    # undo restored the originals — item count unchanged from extraction
    reopened_items = sum(len(d["items"])
                         for d in claim["extraction"]["departments"])
    assert reopened_items == ext["stats"]["item_count"]

    # --- step 14: rate/crosswalk candidates reviewed -------------------
    r = env.client.post("/api/rates/match",
                        {"extraction": claim["extraction"],
                         "scheme": "cghs", "ward": "semi"})
    assert r.status_code == 200, r.get_data(as_text=True)
    rates = r.get_json()
    assert rates["production_enabled"] is True
    assert "base_rate_column" not in rates
    assert rates["rate_source"] == "direct_master_ward_rates"
    stats = rates["stats"]
    assert stats["procedures"] > 0
    # every procedure row is visible in the analysis
    assert len(rates["items"]) == stats["procedures"]
    # unmatched stay visibly pending (nothing silently dropped)
    assert stats["unmatched"] > 0, stats
    unmatched_visible = sum(
        1 for it in rates["items"]
        if (it.get("match") or {}).get("status") == "unmatched")
    assert unmatched_visible == stats["unmatched"]
    # candidate rows are labelled, never approved automatically
    for it in rates["items"]:
        match = it.get("match") or {}
        assert match.get("status") in (
            "unmatched", "candidate", "approved", "pending"), match
        if match.get("status") == "candidate":
            assert not match.get("approved_by_user"), match
    # no production calculation without an approved mapping
    assert stats.get("approved_mappings", 0) == 0
    assert stats.get("ward_calculated", 0) == 0
    for it in rates["items"]:
        calc = it.get("calculation") or {}
        assert calc.get("status") == "mapping_required", calc
        assert calc.get("calculated_amount") is None, calc

    # --- steps 15-18: draft PDF + verification -------------------------
    r = env.client.get(f"/api/claims/cghs/{cid}/pdf/preview")
    assert r.status_code == 200, r.get_data(as_text=True)
    doc = r.get_json()
    assert doc["filename"] == f"cghs_{cid}_claim_draft.pdf"
    pages = _pdf_pages(doc)
    assert len(pages) >= 2

    # draft warning banner on EVERY page; Railway banner never
    for i, text in enumerate(pages, start=1):
        assert CGHS_BANNER in text, f"page {i} missing CGHS draft banner"
        assert "RAILWAY FORMAT" not in text, f"page {i} has Railway banner"

    joined = "\n".join(pages)
    joined_norm = _norm(joined)

    # annexure: every department present (word-order check — cells wrap)
    for d in depts:
        assert _has_words(joined_norm, d["name"]), \
            f"annexure missing dept {d['name']}"

    # finance: printed figures from the bill source present verbatim
    assert totals["printed_grand_total"] in joined_norm
    assert totals["printed_payer_total"] in joined_norm
    assert totals["printed_patient_total"] in joined_norm
    if totals.get("printed_service_amount"):
        assert totals["printed_service_amount"] in joined_norm
    # department totals rendered once each — no doubled grand (2x)
    doubled = str(_paise(totals["printed_grand_total"]) * 2)
    doubled_fmt = f"{_paise(doubled):,.2f}"
    assert doubled_fmt not in joined_norm, "grand total appears doubled"

    # page numbering + repeated headers across the document
    page_marks = re.findall(r"Page \d+ / \d+", joined)
    assert len(page_marks) >= len(pages) - 1, \
        f"page numbering missing ({len(page_marks)} marks)"
    # no empty (clipped-away) pages
    for i, text in enumerate(pages, start=1):
        assert len(text.strip()) > 50, f"page {i} has no extractable text"


# ===========================================================================
# §8 — no plaintext patient identifiers in distributable reports/sources
# ===========================================================================

def test_no_patient_identifiers_in_distributable_sources():
    """Extract each real bill's patient name straight from page 1 (fast
    header read) and prove none of those names appear in any distributable
    file: phase reports, app sources, distributable tests."""
    names = set()
    for path in BILLS:
        if not path.is_file():
            pytest.skip(f"private source PDF unavailable: {path.name}")
        with pdfplumber.open(str(path)) as pdf:
            text = pdf.pages[0].extract_text() or ""
        for m in re.finditer(r"Name\s*:\s*([A-Za-z][A-Za-z .']{2,40})",
                             text):
            probe = m.group(1).strip().rstrip(".")
            tokens = [t for t in probe.split() if len(t) > 1]
            if tokens:
                names.add(" ".join(tokens[:2]))
            if probe:
                names.add(probe)
    assert len(names) >= 3, f"could not derive patient names: {names}"

    targets = list(ROOT.glob("PHASE_*_REPORT.md"))
    targets += [p for p in (ROOT / "app").rglob("*.py")]
    targets += [p for p in (ROOT / "tests").rglob("*.py")
                if "private" not in p.parts]
    assert targets, "no distributable files found to scan"

    for name in names:
        for path in targets:
            content = path.read_text(encoding="utf-8", errors="ignore")
            assert name not in content, \
                f"patient identifier {name!r} leaked into {path}"
