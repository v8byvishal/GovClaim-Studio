"""HFOS-style saved-bill revisions — the 10-step regression from the
CGHS increment brief, plus duplicate-entry / scheme-isolation guards.

Save semantics under test:
  * a new bill (no claim_id) creates ONE claim at revision 1;
  * opening preserves the claim id; saving the open bill updates THE
    SAME claim id — revision +1, original created_at unchanged;
  * the previous revision is retained in ``revision_history`` (audit);
  * Saved Bills never shows duplicate entries for repeated saves;
  * a claim id from the other scheme (or an unknown id) never loads —
    a new claim is created instead;
  * everything survives a server restart (new instance, same data dir).
"""
from __future__ import annotations

import json
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.models import CGHSClaim
from app.server import AppContext, create_server
from app.storage import ClaimStore

_dumps = json.dumps
ROOT = pathlib.Path(__file__).resolve().parents[1]


def _start(base: pathlib.Path):
    ctx = AppContext()
    ctx.store = ClaimStore(base_dir=base / "claims")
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

    def shutdown():
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)

    return _Client(), shutdown


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    base = tmp_path_factory.mktemp("saved-bill-revisions")
    client, shutdown = _start(base)
    try:
        yield client, base
    finally:
        shutdown()


def _create_bill(client, *, title, qty="2", claim_id=None):
    payload = {
        "scheme": "cghs",
        "title": title,
        "patient": {"patient_name": "SYNTHETIC PATIENT"},
        "bill_rows": [{"code": "CN001", "qty": qty, "adj_factor": "100%",
                       "rate": "350.00", "amount": "700.00",
                       "rate_override": "", "department": "",
                       "particular": "Consultation OPD"}],
    }
    if claim_id is not None:
        payload["claim_id"] = claim_id
    res = client.post("/api/claims", payload)
    return res, payload


# ---------------------------------------------------------------------------
# The 10-step regression (one continuous flow, numbered as in the brief)
# ---------------------------------------------------------------------------
def test_saved_bill_revision_regression(env):
    client, base = env

    # 1) create a new CGHS bill  2) record its claim id
    res, payload = _create_bill(client, title="Revision regression")
    assert res.status_code == 201, res.get_json()
    first = res.get_json()
    cid = first["claim_id"]
    created_at = first["created_at"]
    assert first["revision"] == 1

    # 3) open the saved bill
    opened = client.get(f"/api/claims/cghs/{cid}").get_json()
    assert opened["claim_id"] == cid
    assert opened["revision"] == 1
    assert opened["bill_rows"][0]["qty"] == "2"

    # 4) change quantity  5) save again WITH the claim id (as the UI does)
    edited = dict(payload)
    edited["claim_id"] = cid
    edited["bill_rows"] = [dict(payload["bill_rows"][0], qty="5")]
    res2 = client.post("/api/claims", edited)
    assert res2.status_code == 201, res2.get_json()
    second = res2.get_json()

    # 6) the SAME claim id is used
    assert second["claim_id"] == cid
    reopened = client.get(f"/api/claims/cghs/{cid}").get_json()
    assert reopened["claim_id"] == cid

    # 7) revision increments by one
    assert second["revision"] == 2
    assert reopened["revision"] == 2
    # original creation timestamp unchanged
    assert second["created_at"] == created_at
    assert reopened["created_at"] == created_at

    # 8) Saved Bills holds ONE current entry for this bill (no duplicates)
    listing = client.get("/api/claims?scheme=cghs").get_json()
    entries = [c for c in listing.get("claims", [])
               if c.get("title") == "Revision regression"]
    assert len(entries) == 1, [c["claim_id"] for c in entries]
    assert entries[0]["claim_id"] == cid

    # 9) previous values + revision history preserved (audit trail)
    assert reopened["bill_rows"][0]["qty"] == "5"          # current value
    history = reopened["revision_history"]
    assert len(history) == 1
    assert history[0]["revision"] == 1
    assert history[0]["saved_at"]
    snap = history[0]["snapshot"]
    assert snap["bill_rows"][0]["qty"] == "2"              # previous value
    assert snap["patient"]["patient_name"] == "SYNTHETIC PATIENT"
    assert snap["claim_id"] == cid
    assert "revision_history" not in snap                  # no nesting

    # 10) restart and reopen — persistence on disk
    client2, shutdown2 = _start(base)
    try:
        after = client2.get(f"/api/claims/cghs/{cid}").get_json()
        assert after["revision"] == 2
        assert after["bill_rows"][0]["qty"] == "5"
        assert len(after["revision_history"]) == 1
        assert after["revision_history"][0]["snapshot"]["bill_rows"][0]["qty"] \
            == "2"
        listing2 = client2.get("/api/claims?scheme=cghs").get_json()
        entries2 = [c for c in listing2.get("claims", [])
                    if c.get("title") == "Revision regression"]
        assert len(entries2) == 1
    finally:
        shutdown2()


def test_third_save_keeps_one_entry_and_grows_history(env):
    client, _ = env
    res, payload = _create_bill(client, title="Three-save bill")
    cid = res.get_json()["claim_id"]

    p2 = dict(payload); p2["claim_id"] = cid
    p2["bill_rows"] = [dict(payload["bill_rows"][0], qty="3")]
    assert client.post("/api/claims", p2).get_json()["revision"] == 2

    p3 = dict(payload); p3["claim_id"] = cid
    p3["bill_rows"] = [dict(payload["bill_rows"][0], qty="4")]
    assert client.post("/api/claims", p3).get_json()["revision"] == 3

    got = client.get(f"/api/claims/cghs/{cid}").get_json()
    assert got["bill_rows"][0]["qty"] == "4"
    assert [h["revision"] for h in got["revision_history"]] == [1, 2]
    assert got["revision_history"][0]["snapshot"]["bill_rows"][0]["qty"] == "2"
    assert got["revision_history"][1]["snapshot"]["bill_rows"][0]["qty"] == "3"

    listing = client.get("/api/claims?scheme=cghs").get_json()
    entries = [c for c in listing.get("claims", [])
               if c.get("title") == "Three-save bill"]
    assert len(entries) == 1


def test_cross_scheme_claim_id_never_loads(env):
    client, _ = env
    res, payload = _create_bill(client, title="Isolation target")
    cid = res.get_json()["claim_id"]
    before = client.get(f"/api/claims/cghs/{cid}").get_json()

    # a Railway save carrying the CGHS id must create a Railway claim,
    # never open or modify the CGHS document (scheme isolation)
    rw = client.post("/api/claims", {
        "scheme": "railway", "claim_id": cid,
        "title": "Cross scheme attempt", "patient": {}})
    assert rw.status_code == 201, rw.get_json()
    rw_id = rw.get_json()["claim_id"]
    assert rw_id != cid

    after = client.get(f"/api/claims/cghs/{cid}").get_json()
    assert after["revision"] == before["revision"]
    assert after["revision_history"] == before["revision_history"]
    assert after["bill_rows"] == before["bill_rows"]


def test_unknown_claim_id_creates_a_new_claim(env):
    client, _ = env
    res, _ = _create_bill(client, title="Unknown id probe")
    real = res.get_json()["claim_id"]
    other, _ = _create_bill(client, title="Unknown id probe",
                            claim_id="deadbeef0000")
    assert other.status_code == 201
    created = other.get_json()
    assert created["claim_id"] not in (real, "deadbeef0000")
    assert created["revision"] == 1


def test_omitted_keys_keep_stored_values_on_re_save(env):
    client, _ = env
    res, payload = _create_bill(client, title="Omit guard")
    cid = res.get_json()["claim_id"]

    # partial re-save: no bill_rows, no patient — stored values survive
    partial = {"scheme": "cghs", "claim_id": cid, "title": "Omit guard"}
    assert client.post("/api/claims", partial).status_code == 201
    got = client.get(f"/api/claims/cghs/{cid}").get_json()
    assert got["bill_rows"][0]["qty"] == "2"
    assert got["patient"]["patient_name"] == "SYNTHETIC PATIENT"
    assert got["revision"] == 2

    # an EXPLICIT new list replaces the old one (clears are deliberate)
    cleared = dict(payload); cleared["claim_id"] = cid; cleared["bill_rows"] = []
    assert client.post("/api/claims", cleared).status_code == 201
    got2 = client.get(f"/api/claims/cghs/{cid}").get_json()
    assert got2["bill_rows"] == []
    assert got2["revision"] == 3
    # …and the cleared state is still auditable via history
    assert got2["revision_history"][1]["snapshot"]["bill_rows"][0]["qty"] == "2"


def test_old_claims_without_revision_fields_load_with_defaults():
    # documents stored before this feature have no revision keys —
    # from_dict must default them, never crash
    doc = CGHSClaim.from_dict({"scheme": "cghs", "claim_id": "old0001",
                               "title": "legacy"})
    assert doc.revision == 1
    assert doc.revision_history == []


# ---------------------------------------------------------------------------
# UI statics — the shipped page must implement the same semantics
# ---------------------------------------------------------------------------
def _page() -> str:
    return (ROOT / "app" / "static" / "index.html").read_text(
        encoding="utf-8")


def test_ui_save_sends_current_claim_id_and_new_clears_it():
    page = _page()
    # the active save path carries the open bill's claim id
    assert "claim_id: (window.GCSX.claimIdFor" in page
    # "＋ New claim" starts a clean bill: current ids + carried state reset
    assert "dupState.claimId=null" in page
    assert "rateState.claimId=null" in page
    assert "rwState.claimId=null" in page
    assert "window.GCSX.setSheetRows([])" in page
    # no accidental Save-as-New path exists in the shipped page
    assert "saveAsNew" not in page
    assert "Save as New" not in page
