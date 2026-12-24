"""Phase 2 tests: extraction endpoint validation, claim save with extraction
and corrections, and UI wiring markers.

Distributable — uses synthetic payloads only (no patient source PDFs).
"""
from __future__ import annotations

import base64
import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.server import create_server
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def server():
    srv = make_test_server(port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


def _post(url, payload, timeout=30):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **auth_headers(url.rsplit("/api/",1)[0])},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_extract_endpoint_rejects_bad_payloads(server):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    status, data = _post(base + "/api/extract", {})
    assert status == 400 and "data" in data["error"]

    status, data = _post(base + "/api/extract", {"data": "!!not base64!!"})
    assert status == 400

    status, data = _post(base + "/api/extract", {
        "data": base64.b64encode(b"hello world").decode("ascii")})
    assert status == 400 and "PDF" in data["error"]

    status, data = _post(base + "/api/extract", {
        "data": base64.b64encode(b"%PDF-1.4 fake").decode("ascii"),
        "scheme": "unknown"})
    assert status == 400 and "scheme" in data["error"]


def test_claim_save_stores_extraction_and_corrections_separately(server):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    # synthetic values only — no real patient data in distributable tests
    payload = {
        "scheme": "cghs",
        "title": "phase2 roundtrip",
        "patient": {"patient_name": "SYNTHETIC TEST PATIENT",
                    "uhid": "TEST.UHID.0001"},
        "bill": {"bill_number": "TEST-BILL-0001"},
        "finance": {"service_amount": "1,000.00"},
        "extraction": {"source": {"filename": "synthetic.pdf", "pages": 3},
                       "patient": {"patient_name": {"value": "SYNTHETIC TEST PATIENT",
                                                    "raw": "SYNTHETIC TEST PATIENT",
                                                    "page": 1}}},
        "corrections": [{"field": "patientName",
                         "original": "SYNTHETIC TEST PATIENT",
                         "value": "SYNTHETIC TEST PATIENT EDITED",
                         "at": "2026-12-11T00:00:00Z"}],
    }
    status, data = _post(base + "/api/claims", payload)
    assert status == 201 and data["saved"], data
    claim_id = data["claim_id"]
    try:
        with urllib.request.urlopen(urllib.request.Request(
                f"{base}/api/claims/cghs/{claim_id}", headers=auth_headers(base)), timeout=10) as resp:
            stored = json.loads(resp.read().decode("utf-8"))
        # originals preserved in the extraction snapshot
        assert stored["extraction"]["patient"]["patient_name"]["value"] == \
            "SYNTHETIC TEST PATIENT"
        # corrections recorded separately — source value untouched
        assert stored["corrections"][0]["original"] == "SYNTHETIC TEST PATIENT"
        assert stored["corrections"][0]["value"] == "SYNTHETIC TEST PATIENT EDITED"
        assert stored["patient"]["patient_name"] == "SYNTHETIC TEST PATIENT"
        # stored record is encrypted at rest (Phase 2.1)
        claim_file = ROOT / "data" / "claims" / "cghs" / f"{claim_id}.json"
        raw = claim_file.read_text(encoding="utf-8")
        assert "__gcs_enc" in raw and "SYNTHETIC" not in raw
    finally:
        (ROOT / "data" / "claims" / "cghs" / f"{claim_id}.json").unlink(
            missing_ok=True)


def test_ui_is_wired_to_extraction_service():
    """Phase 2 workspace: PDF extraction populates candidates only and
    never overwrites confirmed manual patient corrections."""
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "api('extract'" in html
    assert "api('rates/match'" in html
    assert "extractPatientCandidates" in html
    assert "recordCorrection" in html
    assert "confirmed" in html
    assert "corrections" in html
    assert "data-p=" in html
    assert "data-cand=" in html
    # Phase 2: compact Final Bill PDF + saved-bill PDF endpoints are real
    assert "Connect the final PDF rendering backend" not in html
    assert "'/api/bill/pdf'" in html
    assert "/bill/pdf`" in html
    assert "'claims?" in html
