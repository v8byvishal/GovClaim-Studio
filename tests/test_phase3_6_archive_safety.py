"""Phase 3.6 regression tests: non-executable legacy archive safety.

Synthetic passphrase and synthetic claim identifiers only. No authentication
bypass is installed in the application.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pytest

from app import entry_guard
from tests.auth_helper import TEST_OWNER_PASSPHRASE
from tests.test_phase3_3_security import IDENTIFIERS, _payload, _req
from tests.test_phase3_5_legacy_bypass import (_free_port, _launch, _login,
                                               _stop, ROOT)

PYTHON = os.sys.executable
ARCHIVE = ROOT / "reference" / "original_legacy_app.zip"
ORIGINAL_SHA = "550d20f3e533b2c67272ac95341974009b0a6e54b6143b4d035a814ecce527d4"
ARCHIVE_SHA = "0249b1e40bc4fc62f76ef27b77c66148d20e40906cd3c7ecc363301316b4dc40"
MEMBER = "original_legacy_app.py.txt"


def test_archived_source_is_byte_for_byte_original():
    assert hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() == ARCHIVE_SHA
    with zipfile.ZipFile(ARCHIVE) as zf:
        assert zf.namelist() == [MEMBER]
        assert not any(n.endswith((".py", ".pyc")) or n == "__main__.py"
                       for n in zf.namelist())
        data = zf.read(MEMBER)
    assert len(data) == 2801
    assert hashlib.sha256(data).hexdigest() == ORIGINAL_SHA
    assert not list((ROOT / "reference").glob("*.txt"))
    assert not list((ROOT / "reference").glob("*.py"))


def test_zip_application_cannot_start_legacy_server():
    tmp = Path(tempfile.mkdtemp(prefix="gc36-zip-test-"))
    try:
        proc = subprocess.run([PYTHON, str(ARCHIVE)], cwd=tmp,
                              capture_output=True, text=True, timeout=20)
        combined = proc.stdout + proc.stderr
        assert proc.returncode != 0
        assert "__main__" in combined
        assert not (tmp / "claims.db").exists()
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", 8000))
            sock.listen(1)
        finally:
            sock.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_entry_guard_rejects_modified_launcher_and_text_legacy_copy(tmp_path, monkeypatch):
    # Baseline boundary is intact.
    entry_guard.verify_entrypoint_boundary("127.0.0.1")
    monkeypatch.setattr(entry_guard, "SECURE_LAUNCHER_SHA", "0" * 64)
    with pytest.raises(RuntimeError, match="secure launcher checksum changed"):
        entry_guard.verify_entrypoint_boundary("127.0.0.1")
    monkeypatch.setattr(entry_guard, "SECURE_LAUNCHER_SHA",
                        hashlib.sha256((ROOT / "app.py").read_bytes()).hexdigest())
    monkeypatch.setattr(entry_guard, "PRESERVED_APP_PY_SHA", "0" * 64)
    with pytest.raises(RuntimeError, match="source checksum changed"):
        entry_guard.verify_entrypoint_boundary("127.0.0.1")
    monkeypatch.setattr(entry_guard, "PRESERVED_APP_PY_SHA", ORIGINAL_SHA)
    # A reintroduced plain-text executable legacy copy fails closed.
    (ROOT / "reference" / "original_legacy_app.py.txt").write_bytes(b"")
    try:
        with pytest.raises(RuntimeError, match="plain-text executable legacy"):
            entry_guard.verify_entrypoint_boundary("127.0.0.1")
    finally:
        (ROOT / "reference" / "original_legacy_app.py.txt").unlink()


@pytest.mark.parametrize("label,cmd", [
    ("python app.py", [PYTHON, "app.py"]),
    ("python -m app.server", [PYTHON, "-m", "app.server"]),
    ("python packaging/windows/entry.py", [PYTHON, "packaging/windows/entry.py"]),
])
def test_supported_launchers_secure_boundary_and_saved_claims(label, cmd):
    port = _free_port()
    proc = _launch(cmd, port)
    base = f"http://127.0.0.1:{port}"
    try:
        st, body, _ = _req(base, "GET", "/")
        assert st == 200 and body == (ROOT / "app" / "static" / "index.html").read_bytes()
        st, body, _ = _req(base, "GET", "/api/health")
        assert st == 200 and json.loads(body)["cghs_catalogue"]["count"] == 2594
        for route in ("/api/claims?format=list", "/api/claims?scheme=cghs",
                      "/api/claims?scheme=railway", "/api/claims/1",
                      "/api/claims/cghs/1", "/revisions", "/bill/pdf"):
            st, raw, _ = _req(base, "GET", route)
            assert st == 401 and json.loads(raw).get("auth_required") is True
            assert not any(t.encode() in raw for t in IDENTIFIERS)
        headers, csrf = _login(base)
        st, raw, _ = _req(base, "POST", "/api/claims", _payload(),
                          headers={**headers, "X-GCS-CSRF": csrf})
        assert st == 201, raw
        cid = json.loads(raw)["claim_id"]
        from app.storage import ClaimStore
        try:
            routes = [
                "/api/claims?format=list", "/api/claims?scheme=cghs",
                "/api/claims?scheme=railway", f"/api/claims/{cid}",
                f"/api/claims/cghs/{cid}", f"/api/claims/cghs/{cid}/revisions",
                f"/api/claims/cghs/{cid}/bill/pdf",
                f"/api/claims/cghs/{cid}/pdf/preview",
                f"/api/claims/railway/{cid}",
            ]
            for route in routes:
                st, raw, _ = _req(base, "GET", route)
                assert st == 401, (label, route, st)
                assert not any(t.encode() in raw for t in IDENTIFIERS)
            st, raw, _ = _req(base, "GET", f"/api/claims/cghs/{cid}", headers=headers)
            assert st == 200 and IDENTIFIERS[1].encode() in raw
            st, raw, _ = _req(base, "GET", f"/api/claims/railway/{cid}", headers=headers)
            assert st == 404 and IDENTIFIERS[0].encode() not in raw
            st, raw, _ = _req(base, "GET", f"/api/claims/cghs/{cid}/bill/pdf",
                              headers=headers)
            assert st == 200 and raw.startswith(b"%PDF")
            assert _req(base, "POST", "/api/settings", {"top": 12},
                        headers=headers)[0] == 403
            st, _, _ = _req(base, "POST", "/api/auth/logout", {},
                            headers={**headers, "X-GCS-CSRF": csrf})
            assert st == 200
            for route in routes:
                assert _req(base, "GET", route, headers=headers)[0] == 401
            assert not (ROOT / "claims.db").exists()
        finally:
            try:
                ClaimStore().delete("cghs", cid)
            except Exception:
                pass
    finally:
        _stop(proc)
