"""Phase 3.7 regression tests: ZIP import execution closure.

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
import sys
import tempfile
import zipfile
import zipimport
from pathlib import Path

import pytest

from app import entry_guard
from tests.test_phase3_3_security import IDENTIFIERS, _payload, _req
from tests.test_phase3_5_legacy_bypass import ROOT, _free_port, _launch, _login, _stop

PYTHON = sys.executable
ARCHIVE = ROOT / "reference" / "original_legacy_app.zip"
ARCHIVE_SHA = "0249b1e40bc4fc62f76ef27b77c66148d20e40906cd3c7ecc363301316b4dc40"
MEMBER = "original_legacy_app.py.txt"
ORIGINAL_SHA = "550d20f3e533b2c67272ac95341974009b0a6e54b6143b4d035a814ecce527d4"


def _port_8000_free():
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 8000))
        sock.listen(1)
        return True
    except OSError:
        return False
    finally:
        sock.close()


def test_archive_has_no_executable_python_member():
    assert hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() == ARCHIVE_SHA
    assert not list((ROOT / "reference").glob("*.txt"))
    assert not list((ROOT / "reference").glob("*.py"))
    with zipfile.ZipFile(ARCHIVE) as zf:
        names = zf.namelist()
        assert names == [MEMBER]
        assert not any(n.endswith((".py", ".pyc")) or n == "__main__.py"
                       for n in names)
        data = zf.read(MEMBER)
    assert len(data) == 2801
    assert hashlib.sha256(data).hexdigest() == ORIGINAL_SHA


def test_archive_member_extracts_for_historical_inspection():
    tmp = Path(tempfile.mkdtemp(prefix="gc37-extract-"))
    try:
        with zipfile.ZipFile(ARCHIVE) as zf:
            zf.extract(MEMBER, tmp)
        extracted = tmp / MEMBER
        assert extracted.stat().st_size == 2801
        assert hashlib.sha256(extracted.read_bytes()).hexdigest() == ORIGINAL_SHA
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_zipimport_lookup_cannot_find_legacy_module():
    importer = zipimport.zipimporter(str(ARCHIVE))
    assert importer.find_spec("original_legacy_app") is None
    assert importer.find_spec("__main__") is None
    assert importer.find_spec(MEMBER) is None


def test_python_zip_application_cannot_start_server():
    tmp = Path(tempfile.mkdtemp(prefix="gc37-zipapp-"))
    try:
        proc = subprocess.run([PYTHON, str(ARCHIVE)], cwd=tmp,
                              capture_output=True, text=True, timeout=20)
        combined = proc.stdout + proc.stderr
        assert proc.returncode != 0
        assert "__main__" in combined
        assert not (tmp / "claims.db").exists()
        assert _port_8000_free()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_python_m_import_from_zip_cannot_start_server():
    tmp = Path(tempfile.mkdtemp(prefix="gc37-zipimport-"))
    try:
        zcopy = tmp / "original_legacy_app.zip"
        shutil.copyfile(ARCHIVE, zcopy)
        env = dict(os.environ, PYTHONPATH=str(zcopy), PYTHONUNBUFFERED="1")
        proc = subprocess.run([PYTHON, "-m", "original_legacy_app"], cwd=tmp,
                              env=env, capture_output=True, text=True,
                              timeout=20)
        combined = proc.stdout + proc.stderr
        assert proc.returncode != 0
        assert "No module named original_legacy_app" in combined
        assert "GovClaim Studio: http://127.0.0.1:8000" not in combined
        assert not (tmp / "claims.db").exists()
        assert _port_8000_free()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_entry_guard_enforces_updated_archive_hash_and_member(tmp_path, monkeypatch):
    assert entry_guard.LEGACY_MEMBER == MEMBER
    assert entry_guard.LEGACY_ARCHIVE_SHA == ARCHIVE_SHA
    entry_guard.verify_entrypoint_boundary("127.0.0.1")
    monkeypatch.setattr(entry_guard, "LEGACY_ARCHIVE_SHA", "0" * 64)
    with pytest.raises(RuntimeError, match="archive checksum changed"):
        entry_guard.verify_entrypoint_boundary("127.0.0.1")
    monkeypatch.setattr(entry_guard, "LEGACY_ARCHIVE_SHA", ARCHIVE_SHA)
    bad_zip = tmp_path / "original_legacy_app.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("original_legacy_app.py", b"# synthetic non-importable probe")
    monkeypatch.setattr(entry_guard, "LEGACY_ARCHIVE", bad_zip)
    monkeypatch.setattr(entry_guard, "LEGACY_ARCHIVE_SHA",
                        hashlib.sha256(bad_zip.read_bytes()).hexdigest())
    with pytest.raises(RuntimeError, match="member list changed"):
        entry_guard.verify_entrypoint_boundary("127.0.0.1")


@pytest.mark.parametrize("label,cmd", [
    ("python app.py", [PYTHON, "app.py"]),
    ("python -m app.server", [PYTHON, "-m", "app.server"]),
    ("python packaging/windows/entry.py", [PYTHON, "packaging/windows/entry.py"]),
])
def test_supported_launchers_remain_secured(label, cmd):
    port = _free_port()
    proc = _launch(cmd, port)
    base = f"http://127.0.0.1:{port}"
    try:
        st, body, _ = _req(base, "GET", "/")
        assert st == 200 and body == (ROOT / "app" / "static" / "index.html").read_bytes()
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
            for route in (f"/api/claims/{cid}", f"/api/claims/cghs/{cid}",
                          f"/api/claims/cghs/{cid}/bill/pdf"):
                assert _req(base, "GET", route)[0] == 401
            st, raw, _ = _req(base, "GET", f"/api/claims/cghs/{cid}", headers=headers)
            assert st == 200 and IDENTIFIERS[1].encode() in raw
            st, raw, _ = _req(base, "GET", f"/api/claims/railway/{cid}", headers=headers)
            assert st == 404 and IDENTIFIERS[0].encode() not in raw
            assert _req(base, "POST", "/api/settings", {"top": 12},
                        headers=headers)[0] == 403
            st, _, _ = _req(base, "POST", "/api/auth/logout", {},
                            headers={**headers, "X-GCS-CSRF": csrf})
            assert st == 200
            for route in ("/api/claims?format=list", f"/api/claims/cghs/{cid}"):
                assert _req(base, "GET", route, headers=headers)[0] == 401
            assert not (ROOT / "claims.db").exists()
        finally:
            try:
                ClaimStore().delete("cghs", cid)
            except Exception:
                pass
    finally:
        _stop(proc)
