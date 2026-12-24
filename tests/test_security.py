"""Phase 2.1 security regression tests (distributable — synthetic data only).

Covers: localhost-only default binding, encrypted claim storage at rest,
and in-memory PDF extraction (no temporary source files).
"""
from __future__ import annotations

import hashlib
import importlib
import io
import json
import re
import tempfile
import threading
import urllib.request
from pathlib import Path

import pytest

import app.server as server_mod
from app.crypto import ClaimCipherError, set_key
from app.models import new_claim
from app.server import create_server
from app.storage import ClaimStore
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

ROOT = Path(__file__).resolve().parent.parent
TEST_KEY = bytes(range(32))          # explicit injected test key (32 bytes)


# --------------------------------------------------------------------------
# 1. Default binding is localhost — the ACTUAL default, not a passed value
# --------------------------------------------------------------------------
def test_default_server_binding_is_localhost():
    """create_server() with no host argument must bind 127.0.0.1."""
    assert server_mod.DEFAULT_HOST == "127.0.0.1"
    srv = create_server(port=0)      # no host argument — real default
    try:
        assert srv.server_address[0] == "127.0.0.1"
    finally:
        srv.server_close()


def test_environment_cannot_widen_binding(monkeypatch):
    """GOVCLAIM_HOST must not be able to expose the server on the network."""
    monkeypatch.setenv("GOVCLAIM_HOST", "0.0.0.0")
    try:
        importlib.reload(server_mod)
        assert server_mod.DEFAULT_HOST == "127.0.0.1"
        srv = server_mod.create_server(port=0)
        try:
            assert srv.server_address[0] == "127.0.0.1"
        finally:
            srv.server_close()
    finally:
        monkeypatch.delenv("GOVCLAIM_HOST", raising=False)
        importlib.reload(server_mod)   # restore clean module state


def test_startup_message_shows_local_url():
    srv = create_server(port=0)
    try:
        msg = server_mod._startup_message(srv)
    finally:
        srv.server_close()
    assert "http://127.0.0.1:" in msg
    assert "local only" in msg


# --------------------------------------------------------------------------
# 2. Encrypted claim storage (explicit injected test key)
# --------------------------------------------------------------------------
@pytest.fixture()
def store(tmp_path):
    set_key(None)                     # never rely on ambient key state
    s = ClaimStore(base_dir=tmp_path, key=TEST_KEY)
    yield s
    set_key(None)


def _claim_with_identifiers() -> "object":
    claim = new_claim("cghs")
    claim.title = "SENSITIVE TITLE XYZ"
    claim.patient.patient_name = "SENSITIVE PATIENT NAME"
    claim.patient.uhid = "SENSITIVE.UHID.9999"
    claim.patient.ip_number = "SENSITIVEIP9999"
    claim.bill.bill_number = "SENSITIVE-BILL-9999"
    return claim


def test_save_decrypt_roundtrip(store):
    claim = _claim_with_identifiers()
    path = store.save(claim)
    assert re.fullmatch(r"[a-f0-9]{6,32}\.json", path.name)  # no identifiers
    loaded = store.load("cghs", claim.claim_id)
    assert loaded.patient.patient_name == "SENSITIVE PATIENT NAME"
    assert loaded.patient.uhid == "SENSITIVE.UHID.9999"
    assert loaded.bill.bill_number == "SENSITIVE-BILL-9999"
    assert loaded.title == "SENSITIVE TITLE XYZ"
    # envelope structure
    env = json.loads(path.read_text(encoding="utf-8"))
    assert env["__gcs_enc"] == 1 and env["alg"] == "A256GCM"
    assert env["scheme"] == "cghs" and env["claim_id"] == claim.claim_id
    assert env["nonce"] and env["ct"]


def test_no_plaintext_identifiers_in_stored_file(store):
    claim = _claim_with_identifiers()
    path = store.save(claim)
    raw = path.read_bytes()
    for needle in (b"SENSITIVE PATIENT NAME", b"SENSITIVE.UHID.9999",
                   b"SENSITIVEIP9999", b"SENSITIVE-BILL-9999",
                   b"patient_name", b"uhid"):
        assert needle not in raw, f"plaintext leak: {needle!r}"


def test_tamper_detection(store):
    claim = _claim_with_identifiers()
    path = store.save(claim)
    env = json.loads(path.read_text(encoding="utf-8"))
    ct = bytearray(__import__("base64").b64decode(env["ct"]))
    ct[0] ^= 0xFF                       # flip one ciphertext byte
    env["ct"] = __import__("base64").b64encode(bytes(ct)).decode()
    path.write_text(json.dumps(env), encoding="utf-8")
    with pytest.raises(ClaimCipherError):
        store.load("cghs", claim.claim_id)


def test_wrong_key_rejected(tmp_path):
    claim = _claim_with_identifiers()
    good = ClaimStore(base_dir=tmp_path, key=TEST_KEY)
    good.save(claim)
    # same file, different key
    other = ClaimStore(base_dir=tmp_path, key=bytes(reversed(TEST_KEY)))
    with pytest.raises(ClaimCipherError):
        other.load("cghs", claim.claim_id)


def test_scheme_isolation_and_aad_binding(tmp_path):
    """CGHS/Railway stay separated; a record cannot be relabelled across
    schemes — scheme+claim id are authenticated metadata (AAD)."""
    claim = _claim_with_identifiers()
    cghs_store = ClaimStore(base_dir=tmp_path, key=TEST_KEY)
    path = cghs_store.save(claim)
    # railway namespace must not see it
    with pytest.raises(FileNotFoundError):
        ClaimStore(base_dir=tmp_path, key=TEST_KEY).load(
            "railway", claim.claim_id)
    assert not (tmp_path / "railway" / path.name).exists()
    # relabel the envelope as railway and file it there: AAD mismatch must fail
    env = json.loads(path.read_text(encoding="utf-8"))
    env["scheme"] = "railway"
    (tmp_path / "railway" / path.name).write_text(json.dumps(env),
                                                  encoding="utf-8")
    with pytest.raises(ClaimCipherError):
        ClaimStore(base_dir=tmp_path, key=TEST_KEY).load(
            "railway", claim.claim_id)


def test_list_reads_only_decrypted_metadata(store):
    claim = _claim_with_identifiers()
    store.save(claim)
    rows = store.list("cghs")
    assert len(rows) == 1
    assert rows[0]["patient_name"] == "SENSITIVE PATIENT NAME"
    assert rows[0]["claim_id"] == claim.claim_id
    store.delete("cghs", claim.claim_id)
    assert store.list("cghs") == []


# --------------------------------------------------------------------------
# 3. In-memory PDF extraction — no temporary source files
# --------------------------------------------------------------------------
def _synthetic_pdf(text: str = "GovClaim synthetic test page") -> bytes:
    """Minimal valid one-page PDF, built reproducibly in code."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF").encode()
    return bytes(out)


def test_extract_bill_accepts_bytes_and_bytesio():
    from app.extraction import extract_bill
    pdf = _synthetic_pdf()
    digest = hashlib.sha256(pdf).hexdigest()

    r1 = extract_bill(pdf, filename="upload.pdf")
    r2 = extract_bill(io.BytesIO(pdf), filename="upload.pdf")
    for r in (r1, r2):
        assert r.page_count == 1
        assert r.sha256 == digest
        assert r.source_file == "upload.pdf"
    assert r1.sha256 == r2.sha256


def test_extract_endpoint_uses_memory_only(monkeypatch):
    """The extract route must never write the uploaded PDF to a temp file."""
    import base64 as b64mod

    def _bomb(*_a, **_k):
        raise AssertionError("uploaded patient PDF must not hit the disk")

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _bomb)
    monkeypatch.setattr(tempfile, "mkstemp", _bomb)
    monkeypatch.setattr(tempfile, "TemporaryFile", _bomb)

    pdf = _synthetic_pdf()
    before = set(Path(tempfile.gettempdir()).glob("*.pdf"))
    srv = make_test_server(port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        req = urllib.request.Request(
            base + "/api/extract",
            data=json.dumps({"filename": "synthetic.pdf", "scheme": "cghs",
                             "data": b64mod.b64encode(pdf).decode()}).encode(),
            headers={"Content-Type": "application/json", **auth_headers(base)})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
        assert resp.status == 200
        assert data["source"]["filename"] == "synthetic.pdf"
        assert data["source"]["sha256"] == hashlib.sha256(pdf).hexdigest()
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)
    after = set(Path(tempfile.gettempdir()).glob("*.pdf"))
    assert after == before, "a temporary source PDF appeared on disk"
