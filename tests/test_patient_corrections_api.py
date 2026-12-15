"""Phase 9.6 Section E.1–E.3 / H / K — corrections API, standard-bill
endpoints and format-profile endpoints (acceptance 4, 6).

Synthetic payloads only. Localhost server, no auth bypass, no cloud.
"""
from __future__ import annotations

import base64
import json
import os
import pathlib
import threading
import urllib.error
import urllib.request

import pytest

from app.server import create_server

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    store = tmp_path_factory.mktemp("profiles") / "hospital_profiles.json"
    os.environ["GOVCLAIM_HOSPITAL_PROFILES_PATH"] = str(store)
    srv = create_server(port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)
    os.environ.pop("GOVCLAIM_HOSPITAL_PROFILES_PATH", None)


def _call(method, url, payload=None, timeout=30):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            ct = resp.headers.get("Content-Type", "")
            return resp.status, (json.loads(body.decode("utf-8"))
                                if "json" in ct else body)
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            return exc.code, json.loads(body.decode("utf-8"))
        except Exception:
            return exc.code, body


@pytest.fixture()
def base(server):
    return f"http://127.0.0.1:{server.server_address[1]}"


def _save_synthetic_claim(base, scheme="railway"):
    status, saved = _call("POST", base + "/api/claims", {
        "scheme": scheme,
        "title": "Phase 9.6 synthetic corrections",
        "patient": {
            "patient_name": "SYNTHETIC CORRECTIONS PATIENT",
            "age_raw": "41", "sex": "F",
            "uhid": "SYN-COR-1", "ip_number": "SYN-IP-COR-1",
            "bpl": "YES 998877", "doctor": "DR SYNTHETIC",
            "doa_raw": "2026-11-20 08:00", "dod_raw": "2026-11-25 12:00",
        },
        "bill": {"bill_number": "SYN-COR-BILL-1",
                 "bill_date_raw": "2026-11-26"},
        "extraction": {
            "source": {"filename": "synthetic.pdf", "sha256": "0" * 64,
                       "pages": 1},
            "primary": {
                "patient_name": {"value": "SYNTHETIC CORRECTIONS PATIENT",
                                 "raw": "Name : SYNTHETIC CORRECTIONS "
                                        "PATIENT",
                                 "page": 1, "confidence": "high",
                                 "review": False, "method": "label"},
            },
            "format": {"hospital": {"value": "SYNTHETIC HOSPITAL",
                                    "source": "document_layout_only"}},
        },
    })
    assert status in (200, 201), saved
    return saved["claim_id"]


# ---- acceptance 4: correction lifecycle ---------------------------------
def test_patient_correction_lifecycle(base):
    cid = _save_synthetic_claim(base)

    # original effective value before any correction
    status, resp = _call("GET", base +
                         f"/api/claims/railway/{cid}/standard-bill")
    assert status == 200, resp
    bill = resp["bill"]
    a = {r["key"]: r for r in bill["section_a"]}
    assert a["patient_name"]["value"] == "SYNTHETIC CORRECTIONS PATIENT"
    assert a["patient_name"]["corrected"] is False

    # correct with a mandatory reason
    status, resp = _call("POST", base +
                         f"/api/claims/railway/{cid}/corrections/patient",
                         {"field": "patient_name",
                          "value": "CORRECTED SYNTHETIC NAME",
                          "reason": "registrar dictated wrong name",
                          "user": "tester"})
    assert status == 201, resp
    assert resp["correction"]["reversed"] is False
    assert resp["correction"]["reason"] == "registrar dictated wrong name"
    assert resp["correction"]["original"] == "SYNTHETIC CORRECTIONS PATIENT"

    # extraction snapshot is NEVER overwritten
    status, claim = _call("GET", base + f"/api/claims/railway/{cid}")
    assert status == 200
    snap = claim["extraction"]["primary"]["patient_name"]
    assert snap["value"] == "SYNTHETIC CORRECTIONS PATIENT"
    assert claim["patient"]["patient_name"] == \
        "SYNTHETIC CORRECTIONS PATIENT"

    # standard bill shows the effective value with the original kept
    status, resp = _call("GET", base +
                         f"/api/claims/railway/{cid}/standard-bill")
    assert status == 200
    bill = resp["bill"]
    a = {r["key"]: r for r in bill["section_a"]}
    assert a["patient_name"]["value"] == "CORRECTED SYNTHETIC NAME"
    assert a["patient_name"]["corrected"] is True
    assert a["patient_name"]["original_value"] == \
        "SYNTHETIC CORRECTIONS PATIENT"
    # Section E audit row carries reason + user + original
    rows = bill["section_e"]
    assert any(r["field"] == "patient_name"
               and r["reason"] == "registrar dictated wrong name"
               and r["original"] == "SYNTHETIC CORRECTIONS PATIENT"
               for r in rows)

    # undo restores the effective value; history is kept
    status, undo = _call("POST", base +
                         f"/api/claims/railway/{cid}/corrections/undo",
                         {"field": "patient_name"})
    assert status == 200, undo
    assert undo["correction"]["reversed"] is True

    status, resp = _call("GET", base +
                         f"/api/claims/railway/{cid}/standard-bill")
    bill = resp["bill"]
    a = {r["key"]: r for r in bill["section_a"]}
    assert a["patient_name"]["value"] == "SYNTHETIC CORRECTIONS PATIENT"
    assert a["patient_name"]["corrected"] is False
    # the reversed entry remains visible in the audit trail
    status, claim = _call("GET", base + f"/api/claims/railway/{cid}")
    kept = [c for c in claim["corrections"]
            if c["field"] == "patient_name"]
    assert kept and kept[0]["reversed"] is True
    assert kept[0]["original"] == "SYNTHETIC CORRECTIONS PATIENT"


def test_correction_requires_reason(base):
    cid = _save_synthetic_claim(base)
    status, resp = _call("POST", base +
                         f"/api/claims/railway/{cid}/corrections/patient",
                         {"field": "patient_name", "value": "X"})
    assert status == 400 and "reason" in resp["error"]
    status, resp = _call("POST", base +
                         f"/api/claims/railway/{cid}/corrections/patient",
                         {"field": "patient_name", "value": "  ",
                          "reason": "x"})
    assert status == 400 and "value" in resp["error"]


def test_correction_rejects_non_primary_field(base):
    cid = _save_synthetic_claim(base)
    status, resp = _call("POST", base +
                         f"/api/claims/railway/{cid}/corrections/patient",
                         {"field": "address", "value": "somewhere",
                          "reason": "test"})
    assert status == 400 and "11 primary" in resp["error"]


def test_correction_unknown_claim_404(base):
    status, resp = _call("POST", base +
                         "/api/claims/railway/nope123/corrections/patient",
                         {"field": "patient_name", "value": "X",
                          "reason": "r"})
    assert status == 404


def test_undo_without_correction_404(base):
    cid = _save_synthetic_claim(base)
    status, resp = _call("POST", base +
                         f"/api/claims/railway/{cid}/corrections/undo",
                         {"field": "bpl"})
    assert status == 404


# ---- standard-bill endpoints -------------------------------------------
def test_standard_bill_json_and_pdf(base):
    cid = _save_synthetic_claim(base)
    status, resp = _call("GET", base +
                         f"/api/claims/railway/{cid}/standard-bill")
    assert status == 200
    bill = resp["bill"]
    assert bill["official_format"] is False
    assert len(bill["section_a"]) == 11

    status, pdf = _call("GET", base +
                        f"/api/claims/railway/{cid}/pdf/standard")
    assert status == 200, pdf
    assert pdf["official_format"] is False
    raw = base64.b64decode(pdf["pdf_base64"])
    assert raw.startswith(b"%PDF")
    assert pdf["pages"] >= 1
    assert pdf["filename"].startswith("standard_bill_")


def test_standard_bill_missing_claim_404(base):
    status, _ = _call("GET", base +
                      "/api/claims/railway/absent000000/standard-bill")
    assert status == 404


# ---- format-profile endpoints (approved-only) ---------------------------
def test_profile_propose_approve_list(base):
    status, resp = _call("POST", base + "/api/formats/profiles/propose",
                         {"hospital": "SYNTHETIC FORMAT HOSPITAL",
                          "signature": "abc123def4567890",
                          "column_maps": {"service_name": "Item"},
                          "notes": "verified layout"})
    assert status == 201, resp
    pid = resp["profile"]["id"]
    assert resp["profile"]["status"] == "pending"

    # pending is not yet approved
    status, listing = _call("GET", base + "/api/formats/profiles")
    assert status == 200
    row = [p for p in listing["profiles"] if p["id"] == pid][0]
    assert row["status"] == "pending"

    status, resp = _call("POST", base + "/api/formats/profiles/approve",
                         {"id": pid, "user": "tester"})
    assert status == 200 and resp["profile"]["status"] == "approved"

    status, listing = _call("GET", base + "/api/formats/profiles")
    row = [p for p in listing["profiles"] if p["id"] == pid][0]
    assert row["status"] == "approved"
    # no patient-identifying keys in the stored profile
    blob = json.dumps(listing).lower()
    for token in ("patient_name", "uhid", "attendant"):
        assert token not in blob


def test_profile_reject_and_double_approve(base):
    status, resp = _call("POST", base + "/api/formats/profiles/propose",
                         {"hospital": "REJECT ME HOSPITAL",
                          "signature": "feedfacefeedface"})
    pid = resp["profile"]["id"]
    status, resp = _call("POST", base + "/api/formats/profiles/reject",
                         {"id": pid, "reason": "mapping wrong",
                          "user": "tester"})
    assert status == 200 and resp["profile"]["status"] == "rejected"
    # a rejected profile cannot be approved later
    status, resp = _call("POST", base + "/api/formats/profiles/approve",
                         {"id": pid, "user": "tester"})
    assert status == 400


def test_profile_patient_key_rejected(base):
    status, resp = _call("POST", base + "/api/formats/profiles/propose",
                         {"hospital": "X",
                          "signature": "0011223344556677",
                          "field_aliases": {"patient_name": "Name"}})
    assert status == 400
