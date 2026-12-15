"""Phase 9.5 focused test 19 — the CGHS workflow is UNCHANGED by the
Railway portal-paste removal:

  * CGHS still stores portal_raw byte-exact in portal_paste
  * the CGHS portal parse endpoint still returns evidenced rows
  * CGHS duplicate detection still works on CGHS extractions
  * a Railway claim still IGNORES portal_raw (railway-fields guard)

Reuses the synthetic fixtures from tests/test_duplicates.py.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import threading
import urllib.error
import urllib.request

import pytest

from app.server import AppContext, create_server
from app.storage import ClaimStore

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_duplicates import extraction, item          # noqa: E402

_dumps = json.dumps
SYNTHETIC_PORTAL = (
    "CGHS PORTAL EXPORT (SYNTHETIC)\n"
    "30049099\tSYNTHETIC PARACETAMOL 500MG TABLET\t1\t10.00\t10.00\n"
)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    base = tmp_path_factory.mktemp("p95-cghs-unchanged")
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


def test_cghs_portal_flow_still_works_after_railway_changes(env):
    # -- CGHS save with portal_raw stores the paste byte-exact -----------
    raw = " \r\n\t" + SYNTHETIC_PORTAL + " \r\n"
    status, saved = env("POST", "/api/claims", {
        "scheme": "cghs", "title": "Phase 9.5 synthetic",
        "patient": {"patient_name": "SYNTHETIC PATIENT"},
        "portal_raw": raw})
    assert status in (200, 201), saved
    status, claim = env("GET",
                        f"/api/claims/cghs/{saved['claim_id']}")
    assert status == 200
    stored = claim["portal_paste"]["raw_text"]
    assert stored == raw and stored.encode() == raw.encode()

    # -- the CGHS portal parse endpoint is untouched ---------------------
    status, doc = env("POST", "/api/portal/parse",
                      {"text": SYNTHETIC_PORTAL})
    assert status == 200, doc
    assert doc["parse_status"] == "parsed"
    assert len(doc["rows"]) >= 1
    row = doc["rows"][0]
    assert row["source_text"] and row["confidence"] == "low"
    assert row["review"] is True

    # -- CGHS duplicate detection still works on CGHS extractions -------
    ext = extraction([item(item_name="SYNTHETIC PARACETAMOL 500MG TABLET",
                           sl_no="1"),
                      item(item_name="SYNTHETIC PARACETAMOL 500MG TABLET",
                           sl_no="2", pmis_reference="200000002")])
    status, analysis = env("POST", "/api/duplicates/analyze",
                           {"extraction": ext})
    assert status == 200
    assert analysis["stats"]["groups_total"] == 1

    # -- Railway still IGNORES portal_raw (railway-fields guard) ---------
    status, rw_saved = env("POST", "/api/claims", {
        "scheme": "railway", "title": "Phase 9.5 synthetic",
        "patient": {"patient_name": "SYNTHETIC RAILWAY PATIENT"},
        "portal_raw": SYNTHETIC_PORTAL})
    assert status in (200, 201), rw_saved
    status, rw_claim = env("GET",
                           f"/api/claims/railway/{rw_saved['claim_id']}")
    assert status == 200
    assert rw_claim["portal_paste"] is None      # never stored for railway

    # CGHS UI hooks remain in the shipped page
    html = pathlib.Path(
        __file__).resolve().parents[1] / "app" / "static" / "index.html"
    page = html.read_text(encoding="utf-8")
    assert 'id="portalPaste"' in page
    assert 'id="parsePaste"' in page
    assert "portal:'portalPaste'" in page        # CGHS collect keeps portal
