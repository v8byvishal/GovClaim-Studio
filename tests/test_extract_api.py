"""Phase 2 tests: extraction API endpoint, claim save with extraction and
corrections, and UI wiring markers. Focused HTTP checks only — no browser
automation."""
from __future__ import annotations

import base64
import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.server import create_server

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def server():
    srv = create_server(host="127.0.0.1", port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


def _post(url, payload, timeout=120):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_extract_endpoint_returns_full_result(server):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    raw = (ROOT / "43252.pdf").read_bytes()
    status, data = _post(base + "/api/extract", {
        "filename": "43252.pdf", "scheme": "cghs",
        "data": base64.b64encode(raw).decode("ascii"),
    })
    assert status == 200, data
    assert data["source"]["filename"] == "43252.pdf"
    assert data["source"]["pages"] == 68
    assert len(data["source"]["sha256"]) == 64
    assert data["patient"]["patient_name"]["value"] == "Mr. MICHEAL TOPPO"
    assert data["patient"]["uhid"]["page"] == 1
    assert len(data["departments"]) == 15
    assert data["stats"]["item_count"] == 984
    assert data["totals"]["printed_service_amount"] == "1,488,205.00"
    assert "service_amount_rounding" in data["stats"]["warning_codes"]
    # response must be JSON-serializable evidence, not a summary stub
    item = data["departments"][0]["items"][0]
    assert item["raw_text"] and item["source_page"] >= 1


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
    payload = {
        "scheme": "cghs",
        "title": "phase2 roundtrip",
        "patient": {"patient_name": "Mr. MICHEAL TOPPO", "uhid": "ASHB.0000119023"},
        "bill": {"bill_number": "BPL-ICR-31830"},
        "finance": {"service_amount": "1,488,205.00"},
        "extraction": {"source": {"filename": "43252.pdf", "pages": 68},
                       "patient": {"patient_name": {"value": "Mr. MICHEAL TOPPO",
                                                    "raw": "Mr. MICHEAL TOPPO",
                                                    "page": 1}}},
        "corrections": [{"field": "patientName",
                         "original": "Mr. MICHEAL TOPPO",
                         "value": "Mr. MICHAEL TOPPO",
                         "at": "2026-12-11T00:00:00Z"}],
    }
    status, data = _post(base + "/api/claims", payload, timeout=30)
    assert status == 201 and data["saved"], data
    claim_id = data["claim_id"]
    try:
        with urllib.request.urlopen(
                f"{base}/api/claims/cghs/{claim_id}", timeout=10) as resp:
            stored = json.loads(resp.read().decode("utf-8"))
        # originals preserved in the extraction snapshot
        assert stored["extraction"]["patient"]["patient_name"]["value"] == \
            "Mr. MICHEAL TOPPO"
        # corrections recorded separately — source value untouched
        assert stored["corrections"][0]["original"] == "Mr. MICHEAL TOPPO"
        assert stored["corrections"][0]["value"] == "Mr. MICHAEL TOPPO"
        assert stored["patient"]["patient_name"] == "Mr. MICHEAL TOPPO"
    finally:
        (ROOT / "data" / "claims" / "cghs" / f"{claim_id}.json").unlink(
            missing_ok=True)


def test_ui_is_wired_to_extraction_service():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    # real endpoint + extraction state
    assert "api/extract" in html
    assert "window.GCSX" in html
    assert "extractionPanel" in html
    # uncertainty / discrepancy marks
    assert "review-mark" in html
    assert "warn-item" in html
    # corrections recorded separately from originals
    assert "currentCorrections" in html
    assert "originals" in html
    # dynamic department tabs + evidence column
    assert "data-xdept" in html
    assert "source_page" in html
    # claim generation stays disabled
    assert "Connect the final PDF rendering backend" in html
    # Phase 1 navigation and save wiring preserved
    assert 'id="page-cghs"' in html
    assert "GCS.saveDraft" in html
