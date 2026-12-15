"""Phase 9.5 Section A focused tests 2–4 — master rate overrides:
normal mode rejects rate edits, overrides preserve the original
catalogue value, and no automatic 5% increase exists anywhere.

CGHS catalogue code + rate values are read from the shipped read-only
catalogue (never modified); override files are tmp-isolated.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app import admin, overrides
from app.catalogue import CGHSRateCatalogue
from app.server import AppContext, create_server
from app.storage import ClaimStore

_dumps = json.dumps
REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
CGHS_CATALOGUE = REPO_ROOT / "data" / "catalogue" / "cghs_rates.json"


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    base = tmp_path_factory.mktemp("p95-ovr")
    os.environ["GOVCLAIM_ADMIN_PATH"] = str(base / "admin_pin.json")
    os.environ["GOVCLAIM_ADMIN_PBKDF2_ITERS"] = "1000"
    os.environ["GOVCLAIM_OVERRIDES_PATH"] = str(base / "rate_overrides.json")
    admin.reset_sessions()
    ctx = AppContext()
    ctx.store = ClaimStore(base_dir=base / "claims")
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{srv.server_address[1]}"

    def request(method, path, body=None, token=None):
        data = _dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if data else {}
        if token:
            headers["X-Admin-Token"] = token
        req = urllib.request.Request(base_url + path, data=data,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode() or "{}")

    yield request
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)
    admin.reset_sessions()
    for key in ("GOVCLAIM_ADMIN_PATH", "GOVCLAIM_ADMIN_PBKDF2_ITERS",
                "GOVCLAIM_OVERRIDES_PATH"):
        os.environ.pop(key, None)


def _first_code_and_rates(skip=0):
    cat = CGHSRateCatalogue.load()
    seen = 0
    for rec in cat:
        if rec.rate_non_nabh <= 0:
            continue
        if seen < skip:                 # tests may need distinct codes
            seen += 1
            continue
        return rec.code, {
                "rate_non_nabh": f"{rec.rate_non_nabh:.2f}",
                "rate_nabh": f"{rec.rate_nabh:.2f}",
                "rate_super_speciality": f"{rec.rate_super_speciality:.2f}",
                "description": rec.description,
            }
    raise AssertionError("catalogue has no priced record")


def _enable_admin(request):
    if not admin.pin_is_set():          # module fixture may share a file
        status, body = request("POST", "/api/admin/setup",
                               {"pin": "8181", "confirm_pin": "8181"})
        assert status in (200, 400), body
    status, body = request("POST", "/api/admin/enable", {"pin": "8181"})
    assert status == 200, body
    return body["token"]


# -- test 2: normal mode rejects rate editing ------------------------------
def test_normal_mode_rejects_master_rate_edits(env):
    """Without an active Admin session every override mutation is 403."""
    add = env("POST", "/api/rate-overrides/add",
              {"scheme": "cghs", "code": "X", "override_rate": "1.00",
               "reason": "should be locked"})
    assert add[0] == 403
    assert add[1]["error"] == "admin_required"
    for path, body in (
        ("/api/rate-overrides/update",
         {"scheme": "cghs", "override_id": "ovr-x",
          "override_rate": "2.00", "reason": "nope"}),
        ("/api/rate-overrides/approve",
         {"scheme": "cghs", "override_id": "ovr-x"}),
        ("/api/rate-overrides/revoke",
         {"scheme": "cghs", "override_id": "ovr-x", "reason": "nope"}),
    ):
        status, resp = env("POST", path, body)
        assert status == 403, (path, status, resp)
        assert resp["error"] == "admin_required"
    # reading the table stays available (display only, nothing editable)
    status, resp = env("GET", "/api/rate-overrides?scheme=cghs")
    assert status == 200 and resp["overrides"] == []
    assert resp["admin_active"] is False
    # nothing was written while locked
    assert overrides.list_overrides("cghs") == []


# -- test 3: overrides preserve the original catalogue value ---------------
def test_override_preserves_original_catalogue_value(env):
    token = _enable_admin(env)
    code, rates = _first_code_and_rates()
    before_sha = hashlib.sha256(CGHS_CATALOGUE.read_bytes()).hexdigest()

    status, resp = env("POST", "/api/rate-overrides/add",
                       {"scheme": "cghs", "code": code,
                        "override_rate": "250.00",
                        "reason": "owner-approved adjustment"},
                       token=token)
    assert status == 201, resp
    rec = resp["override"]
    assert rec["status"] == "pending"
    # ORIGINAL catalogue value snapshotted beside the override
    assert rec["original_rates"]["rate_non_nabh"] == rates["rate_non_nabh"]
    assert rec["original_rates"]["rate_nabh"] == rates["rate_nabh"]
    assert (rec["original_rates"]["rate_super_speciality"]
            == rates["rate_super_speciality"])
    assert rec["override_rate"] == "250.00"

    # approve → locked, approval date recorded, history intact
    status, resp = env("POST", "/api/rate-overrides/approve",
                       {"scheme": "cghs", "override_id": rec["override_id"]},
                       token=token)
    assert status == 200 and resp["override"]["status"] == "approved"
    assert resp["override"]["approval_date"]
    actions = [h["action"] for h in resp["override"]["history"]]
    assert actions == ["add", "approve"]
    # approved = locked: editing requires revoke first
    status, resp = env("POST", "/api/rate-overrides/update",
                       {"scheme": "cghs", "override_id": rec["override_id"],
                        "override_rate": "300.00", "reason": "try edit"},
                       token=token)
    assert status == 400 and "locked" in resp["error"]

    # the catalogue FILE is byte-identical — never overwritten
    after_sha = hashlib.sha256(CGHS_CATALOGUE.read_bytes()).hexdigest()
    assert before_sha == after_sha
    # and the catalogue still reports the ORIGINAL rate
    original = CGHSRateCatalogue.load().get(code)
    assert f"{original.rate_non_nabh:.2f}" == rates["rate_non_nabh"]

    # listing shows original + override side by side, searchable
    status, resp = env("GET",
                       f"/api/rate-overrides?scheme=cghs&q={code}")
    assert status == 200 and len(resp["overrides"]) == 1
    row = resp["overrides"][0]
    assert row["original_rates"]["rate_non_nabh"] \
        == rates["rate_non_nabh"]
    assert row["override_rate"] == "250.00"


# -- test 4: no automatic 5% / ±5% / blanket increase ----------------------
def test_no_automatic_five_percent_increase(env):
    token = _enable_admin(env)
    # distinct code — test 3 already holds an override on the first one
    code, rates = _first_code_and_rates(skip=1)
    original = float(rates["rate_non_nabh"])
    # enter a rate that is deliberately NOT original × 1.05
    entered = "111.11"
    assert abs(float(entered) - round(original * 1.05, 2)) > 0.001

    status, resp = env("POST", "/api/rate-overrides/add",
                       {"scheme": "cghs", "code": code,
                        "override_rate": entered,
                        "reason": "exact operator-entered value"},
                       token=token)
    assert status == 201, resp
    rec = resp["override"]
    # stored value is EXACTLY what was typed — nothing computed
    assert rec["override_rate"] == entered
    assert "auto_adjustment" not in rec
    assert "adjustment" not in rec
    assert set(rec["original_rates"]) == {
        "rate_non_nabh", "rate_nabh", "rate_super_speciality"}

    # no percentage math exists anywhere in the overrides module
    src = pathlib.Path(overrides.__file__).read_text(encoding="utf-8")
    for forbidden in ("1.05", "0.05", "* 1.05", "5 percent"):
        assert forbidden not in src, forbidden
    # and no blanket-increase helper is exported
    assert not any("increase" in name or "adjust" in name
                   for name in overrides.__all__)
