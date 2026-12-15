"""MANDATORY Windows DPAPI verification (Phase 10).

Runs ONLY on an actual Windows machine (CI: windows-latest). The module
redirects ``LOCALAPPDATA`` to a temporary directory **before** importing
any ``app.*`` module, so the real ``%LOCALAPPDATA%\\GovClaimStudio``
layout is exercised for the key (and for claims, as the frozen build
does) without touching the runner's profile.

Verified (Phase 10 mandate):

1. First-launch key creation on Windows.
2. The key file is protected with Windows DPAPI **CurrentUser**
   (``CryptProtectData``/``CryptUnprotectData``, flag 0x1): a raw
   ``CryptUnprotectData`` call recovers the exact key; the file on disk
   is NOT the plaintext key.
3. Synthetic CGHS claim: save → module reload (restart) → reopen →
   decrypt → patient data intact.
4. Synthetic Railway claim: save → reopen → decrypt intact.
5. Wrong-key rejection and tampered-record rejection (ClaimCipherError).
6. No plaintext key beside the claims: key file outside the claims
   directory, key bytes absent from every claim file, claims directory
   contains only encrypted envelopes.

Synthetic data only. Production encryption exactly as shipped — nothing
is weakened for testing.
"""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("DPAPI verification requires actual Windows",
                allow_module_level=True)

# --- sandbox FIRST (before any app import resolves module-level paths) ---
SANDBOX = Path(tempfile.mkdtemp(prefix="govclaim_p10_dpapi_"))
os.environ["LOCALAPPDATA"] = str(SANDBOX)
os.environ.pop("GOVCLAIM_RAILWAY_CATALOGUE_PATH", None)
os.environ.pop("RAILWAY_CATALOGUE_JSON", None)

from app import crypto  # noqa: E402  (env set above on purpose)
from app import storage  # noqa: E402
from app.crypto import get_key, key_file_path  # noqa: E402
from app.models import (FinancialSummary, HospitalBillInfo,  # noqa: E402
                        PatientAdmissionDetails, new_claim)
from app.storage import CLAIMS_DIR, ClaimStore  # noqa: E402

KEY_DIR = SANDBOX / "GovClaimStudio"
# Claims live in the same production layout the frozen build uses
# (%LOCALAPPDATA%\\GovClaimStudio\\claims) — explicit base_dir keeps this
# source-mode test hermetic on the runner.
STORE_DIR = KEY_DIR / "claims"


def _store() -> ClaimStore:
    return ClaimStore(base_dir=STORE_DIR)


def _cghs_claim(tag: str):
    claim = new_claim("cghs")
    claim.title = f"DPAPI verify {tag}"
    claim.ward_category = "semi"
    claim.patient = PatientAdmissionDetails(
        patient_name=f"SYNTHETIC DPAPI {tag}", uhid=f"DP-{tag}",
        doctor="DR SYNTHETIC")
    claim.bill = HospitalBillInfo(bill_number=f"DP-BILL-{tag}")
    claim.finance = FinancialSummary(service_amount=Decimal("1000.00"))
    claim.extraction = {
        "source": {"filename": "SYNTHETIC-DPAPI.pdf", "pages": 2,
                   "scheme": "cghs"},
        "patient": {"patient_name": {
            "value": f"SYNTHETIC DPAPI {tag}",
            "raw": f"SYNTHETIC DPAPI {tag}", "page": 1}},
    }
    return claim


def _railway_claim(tag: str):
    claim = new_claim("railway")
    claim.title = f"DPAPI railway {tag}"
    claim.patient = PatientAdmissionDetails(
        patient_name=f"SYNTHETIC RW DPAPI {tag}")
    claim.bill = HospitalBillInfo(bill_number=f"RW-DP-{tag}")
    claim.extraction = {
        "source": {"filename": "SYNTHETIC-RW-DPAPI.pdf", "pages": 2,
                   "scheme": "railway"},
        "patient": {}, "bill": {},
        "finance": {"fields": {}, "normalized": None},
        "totals": {"printed_grand_total": "0.00"},
        "departments": [],
        "stats": {"department_count": 0, "item_count": 0},
        "warnings": [],
    }
    return claim


# ---------------------------------------------------------------------------
# 1 + 2 — first-launch key, DPAPI CurrentUser protection
# ---------------------------------------------------------------------------

def test_first_launch_key_created_under_localappdata_dpapi_protected():
    key = get_key()
    assert isinstance(key, bytes) and len(key) == 32

    path = key_file_path()
    assert path == KEY_DIR / "claim_key.bin", path
    assert path.is_file()
    assert KEY_DIR in path.parents
    assert not str(path).startswith(str(STORE_DIR))
    assert not str(path).startswith(str(CLAIMS_DIR))

    raw = path.read_bytes()
    assert raw != key, "plaintext key written to disk!"
    assert len(raw) != 32, "key file is a raw 32-byte key, not DPAPI-wrapped"

    # raw DPAPI unprotect (CurrentUser, flag 0x1) recovers the exact key
    import ctypes
    import ctypes.wintypes as wt

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_byte))]

    def _blob(data: bytes) -> DATA_BLOB:
        buf = ctypes.create_string_buffer(data)
        b = DATA_BLOB(len(data),
                      ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
        b._keep = buf  # type: ignore[attr-defined]
        return b

    crypt32 = ctypes.windll.crypt32
    out = DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(_blob(raw)), None, None, None, None, 0x1,
        ctypes.byref(out))
    assert ok, "CryptUnprotectData failed — key is not DPAPI CurrentUser"
    try:
        recovered = ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)
    assert recovered == key, "DPAPI round-trip key mismatch"

    assert get_key() == key                      # stable in-process
    importlib.reload(crypto)                    # restart simulation
    assert crypto.get_key() == key              # stable across restart


# ---------------------------------------------------------------------------
# 3 + 4 — synthetic save → restart → reopen → decrypt (both schemes)
# ---------------------------------------------------------------------------

def test_cghs_save_restart_reopen_decrypts():
    key = get_key()
    store = _store()
    claim = _cghs_claim("A1")
    path = store.save(claim)
    assert path.is_file()
    assert path == STORE_DIR / "cghs" / f"{claim.claim_id}.json"

    raw_text = path.read_text(encoding="utf-8")
    assert "__gcs_enc" in raw_text and "A256GCM" in raw_text
    assert "SYNTHETIC DPAPI A1" not in raw_text, "plaintext claim on disk!"

    # restart: reload crypto + storage modules, re-read the key from disk,
    # fresh store — what a new process does
    importlib.reload(crypto)
    importlib.reload(storage)
    assert crypto.get_key() == key
    store2 = storage.ClaimStore(base_dir=STORE_DIR)
    loaded = store2.load("cghs", claim.claim_id)
    assert loaded.patient.patient_name == "SYNTHETIC DPAPI A1"
    assert loaded.bill.bill_number == "DP-BILL-A1"

    # independent envelope decrypt (straight from the file)
    envelope = json.loads(path.read_text(encoding="utf-8"))
    plain = crypto.open_record("cghs", claim.claim_id, envelope, key=key)
    assert b"SYNTHETIC DPAPI A1" in plain


def test_railway_save_reopen_decrypts():
    store = _store()
    claim = _railway_claim("R1")
    path = store.save(claim)
    assert path.is_file()
    assert "__gcs_enc" in path.read_text(encoding="utf-8")

    store2 = _store()          # fresh instance = reopen
    loaded = store2.load("railway", claim.claim_id)
    assert loaded.patient.patient_name == "SYNTHETIC RW DPAPI R1"
    assert loaded.bill.bill_number == "RW-DP-R1"


# ---------------------------------------------------------------------------
# 5 — wrong key and tampering are rejected (never a silent wrong read)
# ---------------------------------------------------------------------------

def test_wrong_key_rejected(monkeypatch):
    store = _store()
    claim = _cghs_claim("WK")
    store.save(claim)
    other_key = bytes(range(32))              # a different 32-byte key
    monkeypatch.setattr(crypto, "get_key", lambda: other_key)
    # crypto.ClaimCipherError (not a stale import): test_cghs... above
    # reloads app.crypto, which rebinds the exception class
    with pytest.raises(crypto.ClaimCipherError):
        store.load("cghs", claim.claim_id)


def test_tampered_record_rejected_then_restores():
    store = _store()
    claim = _cghs_claim("TM")
    path = store.save(claim)
    original = path.read_bytes()

    # flip one character inside the base64 ciphertext value
    doc = json.loads(original.decode("utf-8"))
    ct = doc["ct"]
    mid = len(ct) // 2
    while ct[mid] == "=":
        mid -= 1
    replacement = "A" if ct[mid] != "A" else "B"
    doc["ct"] = ct[:mid] + replacement + ct[mid + 1:]
    path.write_text(json.dumps(doc), encoding="utf-8")

    with pytest.raises(crypto.ClaimCipherError):
        store.load("cghs", claim.claim_id)

    path.write_bytes(original)                # restore
    loaded = store.load("cghs", claim.claim_id)
    assert loaded.patient.patient_name == "SYNTHETIC DPAPI TM"


# ---------------------------------------------------------------------------
# 6 — no plaintext key beside the claims
# ---------------------------------------------------------------------------

def test_no_plaintext_key_beside_claims():
    key = get_key()
    key_path = key_file_path()
    assert key_path.is_file()
    assert key_path.parent == KEY_DIR
    assert not str(key_path).startswith(str(STORE_DIR))
    assert STORE_DIR in KEY_DIR.parents or STORE_DIR.parent == KEY_DIR

    claim_files = sorted(STORE_DIR.rglob("*.json"))
    assert claim_files, "expected at least the synthetic claims"
    for f in claim_files:
        data = f.read_bytes()
        assert b"__gcs_enc" in data, f
        assert key not in data, f"key bytes inside claim file {f}"
        assert b"SYNTHETIC DPAPI" not in data, f"plaintext inside {f}"
        assert "key" not in f.name.lower(), f

    # the key file itself is DPAPI-wrapped, never the key
    assert key_path.read_bytes() != key
    # and it never lives inside the claims directory tree
    assert not any(key_path == f for f in STORE_DIR.rglob("*"))
