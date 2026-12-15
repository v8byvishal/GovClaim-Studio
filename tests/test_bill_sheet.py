"""CGHS-first bill sheet — positional portal parse, "Load Into Bill"
compute (POST /api/bill/compute), claim persistence (bill_rows) and the
sheet UI statics.

Synthetic fixtures only (SYNTHETIC labels) — no real CGHS portal sample
exists in this project (PHASE_3_REPORT.md §2). Money is Decimal
end-to-end; unknown codes must never gain an invented name or rate.
"""
from __future__ import annotations

import json
import pathlib
import threading
import urllib.error
import urllib.request
from decimal import Decimal

import pytest

from app import local_rates
from app.billsheet import (STATUS_INVALID_QTY, STATUS_MISMATCH,
                           STATUS_NOT_FOUND, STATUS_OK, STATUS_RATE_PENDING,
                           compute_rows, generate_ocr_variants,
                           normalize_adj_factor)
from app.catalogue import CGHSRateCatalogue
from app.money import number_to_words
from app.server import AppContext, create_server
from app.storage import ClaimStore

_dumps = json.dumps
ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module", autouse=True)
def _isolated_stores(tmp_path_factory):
    """Isolate the local-rate + override books for EVERY test in this
    module (the direct compute_rows tests never touch ``client``)."""
    import os
    base = tmp_path_factory.mktemp("bill-sheet-stores")
    os.environ["GOVCLAIM_LOCAL_RATES_PATH"] = str(base / "local_rates.json")
    os.environ["GOVCLAIM_OVERRIDES_PATH"] = str(base / "rate_overrides.json")
    yield
    for key in ("GOVCLAIM_LOCAL_RATES_PATH", "GOVCLAIM_OVERRIDES_PATH"):
        os.environ.pop(key, None)


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """Real HTTP server (same pattern as the other distributable tests)
    with an isolated claims dir."""
    base = tmp_path_factory.mktemp("bill-sheet")
    ctx = AppContext()
    ctx.store = ClaimStore(base_dir=pathlib.Path(base / "claims"))
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    http = f"http://127.0.0.1:{srv.server_address[1]}"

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
                http + path, data=data,
                headers={"Content-Type": "application/json"}, method="POST")
            return self._do(req)

        def get(self, path):
            return self._do(urllib.request.Request(http + path, method="GET"))

    api = _Client()
    try:
        yield api
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


@pytest.fixture(scope="module")
def catalogue():
    return CGHSRateCatalogue.load()


# ---------------------------------------------------------------------------
# Parser — HFOS positional layouts (only when NO header was found)
# ---------------------------------------------------------------------------

# SYNTHETIC — NOT a real portal export. 9 cells: s.no | code | desc |
# cost | x | qty | x | adj | total  (HFOS ≥9-col indices 1,3,5,7,8).
PORTAL_9COL = (
    "SYNTHETIC POSITIONAL EXPORT - NOT A REAL CGHS SAMPLE\n"
    "10\tSYN001\tSYNTHETIC PROCEDURE A\t250.00\t1\t2\t-\t100%\t500.00\n"
)
# 5 cells: code | cost | qty | adj | total (HFOS ==5-col indices 0..4).
PORTAL_5COL = "SYN002\t15.50\t10\t100%\t155.00"


def test_positional_9col_row_with_evidence():
    from app.portal import parse_portal
    doc = parse_portal(PORTAL_9COL)
    assert doc["parse_status"] == "parsed"
    assert doc["row_count"] == 1
    row = doc["rows"][0]
    assert row["code"] == "SYN001"
    # positional layouts carry no particular — resolved from the code at
    # bill time, never invented by the parser
    assert row["description"] == ""
    assert row["qty"] == "2"
    assert row["rate"] == "250.00"
    assert row["adj_factor"] == "100%"
    assert row["amount_raw"] == "500.00"
    assert row["amount"] == 500.0
    # evidence: byte-exact source line, low confidence, review flag
    line = PORTAL_9COL.split("\n")[1]
    assert row["source_text"] == line
    assert row["line"] == 2
    assert row["confidence"] == "low"
    assert row["review"] is True
    assert "9-column" in (row["note"] or "")


def test_positional_5col_row():
    from app.portal import parse_portal
    doc = parse_portal(PORTAL_5COL)
    assert doc["row_count"] == 1
    row = doc["rows"][0]
    assert row["code"] == "SYN002"
    assert row["rate"] == "15.50"
    assert row["qty"] == "10"
    assert row["adj_factor"] == "100%"
    assert row["amount_raw"] == "155.00"
    assert row["source_text"] == PORTAL_5COL


def test_header_layout_still_wins_over_positional():
    from app.portal import parse_portal
    text = ("Code\tDescription\tQty\tRate\tAmount\n"
            "SYN003\tSynthetic service\t1\t200.00\t200.00\n")
    doc = parse_portal(text)
    assert doc["row_count"] == 1
    row = doc["rows"][0]
    assert row["description"] == "Synthetic service"
    assert row["amount_raw"] == "200.00"
    assert row["adj_factor"] == ""          # no adj column in this header


def test_non_codelike_headerless_line_keeps_legacy_fallback():
    from app.portal import parse_portal
    # no header, cells[0] not code-like → the pre-existing headerless
    # fallback still runs (qty/rate stay empty, note is the heuristic one)
    doc = parse_portal("abc\t1\t2\t3\t4")
    assert doc["row_count"] == 1
    row = doc["rows"][0]
    assert row["code"] == "abc"
    assert row["qty"] == "" and row["rate"] == ""
    assert row["amount_raw"] == "4"
    assert "heuristic candidate" in (row["note"] or "")


def test_pipe_separated_line_splits_like_hfos_splitline():
    from app.portal import parse_portal
    doc = parse_portal("SYN004 | 12.00 | 3 | 100% | 36.00")
    assert doc["row_count"] == 1
    row = doc["rows"][0]
    assert row["code"] == "SYN004"
    assert row["qty"] == "3"
    assert row["amount_raw"] == "36.00"


# ---------------------------------------------------------------------------
# number_to_words (money) — Indian numbering pins
# ---------------------------------------------------------------------------

def test_number_to_words_pins():
    assert number_to_words(Decimal("355")) == \
        "Three Hundred Fifty Five Rupees Only"
    assert number_to_words(Decimal("1234.56")) == ("One Thousand Two Hundred "
                                                   "Thirty Four Rupees and "
                                                   "Fifty Six Paise Only")
    assert number_to_words(Decimal("100000")) == "One Lakh Rupees Only"
    assert number_to_words(Decimal("10000000")) == "One Crore Rupees Only"
    assert number_to_words(Decimal("-25")) == "Minus Twenty Five Rupees Only"
    assert number_to_words(Decimal("0")) == "Zero Rupees Only"


def test_normalize_adj_factor_pins():
    assert normalize_adj_factor("100%") == Decimal("1")
    assert normalize_adj_factor("50%") == Decimal("0.5")
    assert normalize_adj_factor("50") == Decimal("0.5")   # >1 = percent
    assert normalize_adj_factor("0.5") == Decimal("0.5")
    assert normalize_adj_factor("") == Decimal("1")
    assert normalize_adj_factor(None) == Decimal("1")


def test_generate_ocr_variants_single_substitution():
    variants = generate_ocr_variants("CNOO1")
    assert "CN001" in variants          # O → 0 (both occurrences)
    assert "CNOO1" not in variants      # original never re-proposed
    assert generate_ocr_variants("") == []


# ---------------------------------------------------------------------------
# Compute engine (direct) — approved sources only, Decimal only
# ---------------------------------------------------------------------------

def _row(**kw):
    base = {"code": "", "qty": "1", "adj_factor": "100%",
            "rate": "", "amount": "", "rate_override": ""}
    base.update(kw)
    return base


def test_catalogue_code_uses_portal_source_rate_with_reference_rates(
        catalogue):
    out = compute_rows([_row(code="CN001", qty="2", rate="350.00",
                             amount="700.00")],
                       scheme="cghs", catalogue=catalogue)
    row = out["rows"][0]
    assert row["status"] == STATUS_OK
    assert row["particular"] == "Consultation OPD"
    assert row["rate"] == "350.00"
    assert row["rate_source"] == "portal_source"
    assert row["bill_qty"] == "2.00"
    assert row["amount"] == "700.00"
    # the three printed reference rates are surfaced (base column is
    # unconfirmed in production — no single list rate is invented)
    assert isinstance(row["reference_rates"], dict)
    assert "rate_non_nabh" in row["reference_rates"]
    assert "base-rate column unconfirmed" in row["note"]
    assert out["totals"]["amount"] == "700.00"
    assert out["total_words"] == number_to_words(Decimal("700.00"))
    assert out["counts"]["ok"] == 1


def test_local_rate_positive_is_fixed_and_wins_over_portal_rate(
        catalogue):
    local_rates.add_entry("cghs", "LOC-FIX", "Synthetic fixed dressing",
                          "25.50", reason="synthetic local rate")
    try:
        out = compute_rows([_row(code="LOC-FIX", qty="2", rate="54.30")],
                           scheme="cghs", catalogue=catalogue)
        row = out["rows"][0]
        assert row["status"] == STATUS_OK
        assert row["rate_source"] == "local_fixed"
        assert row["rate"] == "25.50"
        assert row["amount"] == "51.00"          # 25.50 × 2, not portal
        assert row["particular"] == "Synthetic fixed dressing"
    finally:
        _remove_local("LOC-FIX")


def test_local_rate_zero_passes_through_the_portal_rate(catalogue):
    local_rates.add_entry("cghs", "LOC-PASS", "Synthetic supply", "0",
                          reason="synthetic pass-through")
    try:
        out = compute_rows([_row(code="LOC-PASS", qty="1", rate="54.30")],
                           scheme="cghs", catalogue=catalogue)
        row = out["rows"][0]
        assert row["status"] == STATUS_OK
        assert row["rate_source"] == "local_passthrough"
        assert row["rate"] == "54.30"
        assert row["amount"] == "54.30"
        # pass-through without a portal rate stays pending — never zero
        out2 = compute_rows([_row(code="LOC-PASS", qty="1")],
                            scheme="cghs", catalogue=catalogue)
        assert out2["rows"][0]["status"] == STATUS_RATE_PENDING
    finally:
        _remove_local("LOC-PASS")


def _remove_local(code):
    try:
        local_rates.deactivate_entry("cghs", code, confirm=True,
                                     reason="test cleanup")
    except Exception:
        pass


def test_catalogue_code_without_any_rate_is_rate_pending(catalogue):
    out = compute_rows([_row(code="CN001")], scheme="cghs",
                       catalogue=catalogue)
    row = out["rows"][0]
    assert row["status"] == STATUS_RATE_PENDING
    assert row["particular"] == "Consultation OPD"
    assert row["amount"] is None
    assert row["reference_rates"]
    assert out["counts"]["rate_pending"] == 1
    assert out["totals"]["amount"] == "0.00"


def test_unknown_code_never_invents_name_or_rate(catalogue):
    out = compute_rows([_row(code="ZZZ999")], scheme="cghs",
                       catalogue=catalogue)
    row = out["rows"][0]
    assert row["status"] == STATUS_NOT_FOUND
    assert row["particular"] == ""
    assert row["rate"] is None
    assert row["amount"] is None
    assert row["candidates"] == []
    assert any("not found" in i for i in row["issues"])
    assert out["counts"]["code_not_found"] == 1


def test_ocr_candidates_are_suggested_never_auto_applied(catalogue):
    out = compute_rows([_row(code="CNOO1")], scheme="cghs",
                       catalogue=catalogue)
    row = out["rows"][0]
    # typed with letter-O; CN001 (digit zero) is only a SUGGESTION
    assert row["status"] == STATUS_NOT_FOUND
    assert row["code"] == "CNOO1"            # the row keeps the typed code
    assert any(c["code"] == "CN001" for c in row["candidates"])
    cand = next(c for c in row["candidates"] if c["code"] == "CN001")
    assert cand["particular"] == "Consultation OPD"


def test_invalid_qty_and_invalid_rate_are_flagged(catalogue):
    out = compute_rows([_row(code="CN001", qty="abc", rate="350.00"),
                        _row(code="CN001", qty="1", rate="350.00",
                             rate_override="not-a-rate")],
                       scheme="cghs", catalogue=catalogue)
    assert out["rows"][0]["status"] == STATUS_INVALID_QTY
    assert out["rows"][0]["amount"] is None
    # a typed-but-unparseable rate must never be silently ignored
    assert out["rows"][1]["status"] == "INVALID RATE"
    assert out["counts"]["invalid_qty"] == 1
    assert out["counts"]["invalid_rate"] == 1


def test_amount_mismatch_flags_portal_total(catalogue):
    out = compute_rows([_row(code="CN001", qty="2", rate="350.00",
                             amount="999.00")],
                       scheme="cghs", catalogue=catalogue)
    row = out["rows"][0]
    assert row["status"] == STATUS_MISMATCH
    assert row["amount"] == "700.00"          # computed value still shown
    assert any("999.00" in i for i in row["issues"])
    assert out["counts"]["amount_mismatch"] == 1


def test_user_rate_override_wins_but_only_for_that_row(catalogue):
    out = compute_rows([_row(code="CN001", qty="1", rate="350.00",
                             rate_override="400")],
                       scheme="cghs", catalogue=catalogue)
    row = out["rows"][0]
    assert row["status"] == STATUS_OK
    assert row["rate"] == "400.00"
    assert row["rate_source"] == "user"
    assert row["amount"] == "400.00"


def test_adjustment_factor_scales_bill_qty(catalogue):
    out = compute_rows([_row(code="CN001", qty="2", adj_factor="50%",
                             rate="350.00")],
                       scheme="cghs", catalogue=catalogue)
    row = out["rows"][0]
    assert row["bill_qty"] == "1.00"
    assert row["amount"] == "350.00"


def test_non_positive_adjustment_factor_is_flagged(catalogue):
    out = compute_rows([_row(code="CN001", qty="2", adj_factor="0",
                             rate="350.00")],
                       scheme="cghs", catalogue=catalogue)
    assert out["rows"][0]["status"] == STATUS_INVALID_QTY
    assert out["rows"][0]["amount"] is None


# ---------------------------------------------------------------------------
# API — POST /api/bill/compute
# ---------------------------------------------------------------------------

def test_compute_api_happy_path(client):
    res = client.post("/api/bill/compute", {
        "scheme": "cghs",
        "rows": [_row(code="CN001", qty="2", rate="350.00",
                      amount="700.00")]})
    assert res.status_code == 200
    data = res.get_json()
    assert data["scheme"] == "cghs"
    assert data["rows"][0]["status"] == STATUS_OK
    assert data["totals"]["amount"] == "700.00"
    assert data["total_words"].endswith("Rupees Only")
    assert data["issues"] == []


def test_compute_api_validation(client):
    assert client.post("/api/bill/compute", {}).status_code == 400
    assert client.post("/api/bill/compute",
                       {"scheme": "unknown-x", "rows": []}).status_code == 400
    assert client.post("/api/bill/compute",
                       {"scheme": "cghs", "rows": "nope"}).status_code == 400
    assert client.post("/api/bill/compute",
                       {"scheme": "cghs",
                        "rows": ["not-an-object"]}).status_code == 400
    # empty sheet is valid — zeros, not an error
    res = client.post("/api/bill/compute", {"scheme": "cghs", "rows": []})
    assert res.status_code == 200
    assert res.get_json()["totals"]["amount"] == "0.00"


def test_compute_api_never_leaks_other_scheme_codes(client):
    # a Railway-only custom code must not resolve on the CGHS sheet
    res = client.post("/api/bill/compute", {
        "scheme": "cghs", "rows": [_row(code="RW-SYN-ONLY")]})
    assert res.status_code == 200
    row = res.get_json()["rows"][0]
    assert row["status"] == STATUS_NOT_FOUND
    assert row["particular"] == ""


# ---------------------------------------------------------------------------
# Persistence — bill_rows roundtrip + Phase-7 omit rule
# ---------------------------------------------------------------------------

def test_claim_bill_rows_roundtrip_and_resend(client):
    """bill_rows persist on save and travel on a UI-style full re-save.

    Existing (unchanged) save semantics: POST /api/claims stores the
    payload as a claim record and the UI re-sends full state on every
    save. What must hold for the sheet: a saved draft reloads with its
    rows byte-faithful, and a re-save carrying the sheet keeps them.
    """
    sent = [{"code": "SYN001", "qty": "2", "adj_factor": "100%",
             "rate": "250.00", "amount": "500.00", "rate_override": "",
             "department": "Surgery", "particular": "Synthetic procedure"}]
    res = client.post("/api/claims", {
        "scheme": "cghs", "title": "Bill sheet synthetic",
        "patient": {"patient_name": "SYNTHETIC PATIENT"},
        "bill_rows": sent})
    assert res.status_code == 201, res.get_json()
    claim_id = res.get_json()["claim_id"]

    got = client.get(f"/api/claims/cghs/{claim_id}").get_json()
    assert got["bill_rows"] == sent
    assert got["bill_rows"][0]["code"] == "SYN001"
    assert got["bill_rows"][0]["department"] == "Surgery"

    # UI-style re-save: the payload carries the sheet (as the CGHS save
    # button does) — the re-saved claim must carry it too, byte-faithful
    res2 = client.post("/api/claims", {
        "scheme": "cghs", "claim_id": claim_id,
        "title": "Bill sheet synthetic",
        "patient": {"patient_name": "SYNTHETIC PATIENT"},
        "bill_rows": sent})
    assert res2.status_code == 201, res2.get_json()
    got2 = client.get(
        f"/api/claims/cghs/{res2.get_json()['claim_id']}").get_json()
    assert got2["bill_rows"] == sent

    # a save that omits the key stores the default empty sheet for THAT
    # record (the Phase-7 omit carry-over only applies when a prior
    # record with the same id is loaded — saves create a new record)
    res3 = client.post("/api/claims", {
        "scheme": "cghs", "title": "Bill sheet synthetic",
        "patient": {"patient_name": "SYNTHETIC PATIENT"}})
    assert res3.status_code == 201, res3.get_json()
    got3 = client.get(
        f"/api/claims/cghs/{res3.get_json()['claim_id']}").get_json()
    assert got3["bill_rows"] == []


def test_claim_save_rejects_malformed_bill_rows(client):
    res = client.post("/api/claims", {
        "scheme": "cghs", "title": "bad bill_rows",
        "bill_rows": "not-a-list"})
    assert res.status_code == 400
    assert "bill_rows" in res.get_json().get("error", "")


def test_railway_claim_without_bill_rows_unaffected(client):
    # Railway keeps its existing shape — no bill_rows key required and
    # none is invented by the server for Railway saves.
    res = client.post("/api/claims", {
        "scheme": "railway", "title": "Railway no-sheet synthetic",
        "patient": {"patient_name": "SYNTHETIC RAILWAY PATIENT"}})
    assert res.status_code == 201, res.get_json()
    got = client.get(
        f"/api/claims/railway/{res.get_json()['claim_id']}").get_json()
    assert got.get("bill_rows") in ([], None)


# ---------------------------------------------------------------------------
# UI statics — the shipped CGHS page carries the sheet (no browser here:
# static asserts only, per the reporting discipline)
# ---------------------------------------------------------------------------

def _page() -> str:
    return (ROOT / "app" / "static" / "index.html").read_text(
        encoding="utf-8")


def test_sheet_ui_statics():
    page = _page()
    # sheet table with the exact workspace columns, in order
    assert 'id="billSheet"' in page
    assert ('<th>Code</th><th>Particular</th><th>Rate</th>'
            '<th>Quantity</th><th>Amount</th><th>Department</th>'
            '<th>Action</th>') in page
    assert 'id="sheetRows"' in page
    assert 'id="loadIntoBill"' in page and "Load Into Bill" in page
    assert 'id="addSheetRow"' in page
    assert 'id="printBill"' in page and 'id="printSheetBtn"' in page
    assert 'id="sheetValidation"' in page
    assert 'id="sheetTotal"' in page and 'id="sheetTotalWords"' in page
    # engine wiring
    assert "api/bill/compute" in page
    assert "window.GCSX.getSheetRows" in page
    assert "window.GCSX.setSheetRows" in page
    assert "out.bill_rows=" in page          # collect() ships the sheet
    assert "c.bill_rows" in page             # openClaim restores it
    # keyboard: Enter moves code → qty inside the sheet
    assert "ev.key!=='Enter'" in page
    assert 'data-f="qty"' in page
    # print stylesheet for the workspace
    assert "@media print" in page
    # no HFOS-style rate locks / padlocks anywhere in the shipped page
    assert "rateLock" not in page
    assert "rate-lock" not in page
    assert "🔒" not in page


def test_sheet_ui_keeps_existing_portal_pins():
    page = _page()
    # the Phase-9.5 pins stay untouched by the sheet increment
    assert 'id="portalPaste"' in page
    assert 'id="parsePaste"' in page
    assert "portal:'portalPaste'" in page
