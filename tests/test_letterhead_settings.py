"""Phase 9.5 Section C focused tests 8–9 — Letterhead & Print:
save / reload / reset (plus presets), and every page of a CGHS PDF
reserves the configured top letterhead area (completely blank).

All values are synthetic; the test claim uses a labelled SYNTHETIC
extraction payload (no patient PDFs).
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
from app.settings import (DEFAULT_LETTERHEAD, PRESETS, apply_preset,
                          validate_letterhead)
from app.storage import ClaimStore

_dumps = json.dumps
MM = 72.0 / 25.4            # millimetre → PDF point


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    base = tmp_path_factory.mktemp("p95-letterhead")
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
    os.environ.pop("GOVCLAIM_SETTINGS_PATH", None)


def _synthetic_extraction():
    items = []
    for i in range(1, 21):
        items.append({
            "department": "IP Pharmacy", "section": "payer",
            "sl_no": str(i), "service_code": f"SYN{i:03d}",
            "description_raw": f"SYNTHETIC ITEM {i} ( HSN:30049099 )",
            "item_name": f"SYNTHETIC ITEM {i}", "hsn": "30049099",
            "pmis_reference": f"2000000{i:02d}", "alias_parts": [],
            "qty": "1.00", "unit": "each", "unit_rate": "10.00",
            "amount": "10.00", "source_page": 4,
        })
    depts = [
        {"name": "IP Pharmacy", "section": "payer", "pages": [4],
         "printed_subtotals": [], "printed_dept_total": None,
         "computed_total": "0.00", "items": items},
        {"name": "Ward Consumables", "section": "payer", "pages": [5],
         "printed_subtotals": [], "printed_dept_total": None,
         "computed_total": "0.00", "items": list(items)},
    ]
    return {
        "source": {"filename": "SYNTHETIC.pdf", "sha256": "0" * 64,
                   "pages": 6, "scheme": "cghs"},
        "departments": depts,
        "stats": {"department_count": 2, "item_count": 40},
        "warnings": [],
    }


def _save_claim(request):
    payload = {
        "scheme": "cghs", "title": "Letterhead synthetic",
        "patient": {"patient_name": "SYNTHETIC PATIENT",
                    "uhid": "SYN-UHID-LH"},
        "extraction": _synthetic_extraction(),
    }
    status, body = request("POST", "/api/claims", payload)
    assert status in (200, 201), body
    return body["claim_id"]


# -- test 8: save / reload / reset (+ presets) -----------------------------
def test_letterhead_save_reload_reset(env):
    # factory defaults (identical to the Phase 1–9 layout)
    status, body = env("GET", "/api/settings")
    assert status == 200
    assert body["letterhead"] == DEFAULT_LETTERHEAD == {
        "top": 14, "bottom": 18, "left": 14, "right": 14}
    assert body["presets"]["standard"] == {"top": 60, "bottom": 20,
                                           "left": 12, "right": 12}

    # save the Standard letterhead preset values
    status, body = env("POST", "/api/settings/letterhead",
                       {"letterhead": {"top": 60, "bottom": 20,
                                       "left": 12, "right": 12}})
    assert status == 200 and body["saved"] is True
    assert body["letterhead"]["top"] == 60

    # reload returns exactly what was stored
    status, body = env("GET", "/api/settings")
    assert body["letterhead"] == {"top": 60, "bottom": 20,
                                  "left": 12, "right": 12}

    # manual adjustment after a preset is allowed and persists
    status, body = env("POST", "/api/settings/letterhead",
                       {"letterhead": {"top": 47.5, "bottom": 20,
                                       "left": 12, "right": 15}})
    assert status == 200 and body["letterhead"]["top"] == 47.5
    status, body = env("GET", "/api/settings")
    assert body["letterhead"]["right"] == 15

    # invalid values are rejected explicitly, never silently clamped
    status, body = env("POST", "/api/settings/letterhead",
                       {"letterhead": {"top": 5, "bottom": 20,
                                       "left": 12, "right": 12}})
    assert status == 400 and "out of range" in body["error"]
    status, body = env("POST", "/api/settings/letterhead",
                       {"letterhead": {"top": "wide", "bottom": 20,
                                       "left": 12, "right": 12}})
    assert status == 400

    # Reset Defaults restores the factory layout
    status, body = env("POST", "/api/settings/letterhead/reset", {})
    assert status == 200 and body["reset"] is True
    status, body = env("GET", "/api/settings")
    assert body["letterhead"] == DEFAULT_LETTERHEAD

    # preset helpers: standard is fixed; short/plain retain the others
    assert apply_preset("standard", {"top": 14, "bottom": 18,
                                     "left": 14, "right": 14}) \
        == PRESETS["standard"]
    short = apply_preset("short", {"top": 14, "bottom": 18,
                                   "left": 14, "right": 14})
    assert short == {"top": 45, "bottom": 18, "left": 14, "right": 14}
    plain = apply_preset("plain", short)
    assert plain["top"] == 15 and plain["bottom"] == 18
    with pytest.raises(ValueError):
        apply_preset("fancy")
    with pytest.raises(ValueError):
        validate_letterhead({"top": 999, "bottom": 18,
                             "left": 14, "right": 14})


# -- test 9: every page reserves the top letterhead area -------------------
def test_every_page_reserves_top_letterhead_area(env):
    claim_id = _save_claim(env)
    # configure a tall letterhead (Standard preset)
    status, body = env("POST", "/api/settings/letterhead",
                       {"letterhead": {"top": 55, "bottom": 20,
                                       "left": 12, "right": 12}})
    assert status == 200, body

    status, body = env("GET",
                       f"/api/claims/cghs/{claim_id}/pdf/preview")
    assert status == 200, body
    data = base64.b64decode(body["pdf_base64"])
    assert body["pages"] >= 2, "need multiple pages to prove every page"

    reserved_pt = 55 * MM
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        assert len(pdf.pages) == body["pages"]
        for page_no, page in enumerate(pdf.pages, start=1):
            words = page.extract_words() or []
            assert words, f"page {page_no} has no text at all"
            offenders = [w for w in words
                         if w["top"] < reserved_pt - 1.0]
            assert not offenders, (
                f"page {page_no}: content inside the reserved letterhead "
                f"area: {offenders[:3]}")
            # the draft banner + page numbers live in the bottom margin,
            # never inside the reserved top area (covered by the same
            # word scan) and the printable area still renders content
            assert any(w["top"] >= reserved_pt for w in words)

    # Test Print Preview page follows the same rule
    status, body = env("GET", "/api/settings/letterhead/test-pdf")
    assert status == 200
    with pdfplumber.open(io.BytesIO(
            base64.b64decode(body["pdf_base64"]))) as pdf:
        for page in pdf.pages:
            words = page.extract_words() or []
            assert all(w["top"] >= reserved_pt - 1.0 for w in words)

    # resetting afterwards returns drafts to the default layout
    env("POST", "/api/settings/letterhead/reset", {})
    status, body = env("GET", "/api/settings")
    assert body["letterhead"] == DEFAULT_LETTERHEAD
