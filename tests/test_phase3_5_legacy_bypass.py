"""Phase 3.5 closure regression tests: legacy app.py authentication bypass.

Synthetic test fixtures and synthetic passphrase only. No bypass harness is
installed in the application; every test uses real HTTP requests and real
Owner/Admin sessions.
"""
from __future__ import annotations

import hashlib
import json
import os
import zipfile
import socket
import sqlite3
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app import entry_guard
from app.auth import ABSOLUTE_TTL_SECONDS, IDLE_TTL_SECONDS, OwnerAuth
from app.server import create_server
from tests.auth_helper import TEST_OWNER_PASSPHRASE
from tests.test_phase3_3_security import IDENTIFIERS, _payload, _req

ROOT = Path(__file__).resolve().parent.parent
PYTHON = sys.executable
REF_ARCHIVE = ROOT / "reference" / "original_legacy_app.zip"
ORIGINAL_LEGACY_SHA = "550d20f3e533b2c67272ac95341974009b0a6e54b6143b4d035a814ecce527d4"


def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _launch(cmd, port):
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONPATH=str(ROOT),
               GOVCLAIM_OWNER_PASSPHRASE=TEST_OWNER_PASSPHRASE,
               GOVCLAIM_PORT=str(port))
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    for _ in range(120):
        if proc.poll() is not None:
            raise AssertionError("launcher exited early: " + proc.stdout.read())
        try:
            conn = socket.create_connection(("127.0.0.1", port), 0.2)
            conn.close()
            return proc
        except OSError:
            threading.Event().wait(0.05)
    proc.terminate()
    raise AssertionError("launcher did not bind 127.0.0.1")


def _stop(proc):
    proc.terminate()
    try:
        proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate(timeout=10)


def _inproc_server(clock):
    auth = OwnerAuth(passphrase=TEST_OWNER_PASSPHRASE, clock=lambda: clock[0])
    srv = create_server(port=0, auth=auth)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, thread, f"http://127.0.0.1:{srv.server_address[1]}"


def _login(base):
    st, raw, headers = _req(base, "POST", "/api/auth/login",
                            {"passphrase": TEST_OWNER_PASSPHRASE})
    assert st == 200, raw
    return ({ "Cookie": headers["Set-Cookie"].split(";")[0] },
            json.loads(raw)["csrf_token"])


# 1 — Preserved original source --------------------------------------------
def test_original_legacy_source_preserved_byte_for_byte():
    with zipfile.ZipFile(REF_ARCHIVE) as archive:
        assert archive.namelist() == ["original_legacy_app.py.txt"]
        assert not any(n.endswith((".py", ".pyc")) or n == "__main__.py"
                       for n in archive.namelist())
        data = archive.read("original_legacy_app.py.txt")
    assert len(data) == 2801
    assert hashlib.sha256(data).hexdigest() == ORIGINAL_LEGACY_SHA
    assert b"sqlite3" in data and b"ThreadingHTTPServer" in data
    assert entry_guard.PRESERVED_APP_PY_SHA == ORIGINAL_LEGACY_SHA
    assert entry_guard.LEGACY_ARCHIVE == REF_ARCHIVE


def test_root_app_py_is_minimal_secure_launcher():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "from app.server import main" in src
    assert "sys.exit(main())" in src
    for forbidden in ("sqlite3", "claims.db", "BaseHTTPRequestHandler",
                      "ThreadingHTTPServer", "index.html"):
        assert forbidden not in src
    assert hashlib.sha256((ROOT / "app.py").read_bytes()).hexdigest() == \
        entry_guard.SECURE_LAUNCHER_SHA


# 2 — Root python app.py starts the secured application --------------------
def test_python_app_py_uses_secured_server_and_blocks_unauth():
    port = _free_port()
    proc = _launch([PYTHON, "app.py"], port)
    base = f"http://127.0.0.1:{port}"
    try:
        st, body, _ = _req(base, "GET", "/")
        assert st == 200 and body == (ROOT / "app" / "static" / "index.html").read_bytes()
        st, body, _ = _req(base, "GET", "/api/health")
        assert st == 200 and json.loads(body)["cghs_catalogue"]["count"] == 2594
        st, body, _ = _req(base, "GET", "/api/auth/session")
        assert st == 200 and json.loads(body)["authenticated"] is False
        for route in ("/api/claims?format=list", "/api/claims?scheme=cghs",
                      "/api/claims?scheme=railway", "/api/claims/1",
                      "/api/claims/cghs/1", "/revisions", "/bill/pdf"):
            st, raw, _ = _req(base, "GET", route)
            assert st == 401 and json.loads(raw).get("auth_required") is True
            assert not any(t.encode() in raw for t in IDENTIFIERS)
        assert not (ROOT / "claims.db").exists()
    finally:
        _stop(proc)


def test_python_app_py_saved_claim_auth_csrf_logout_and_isolation():
    port = _free_port()
    proc = _launch([PYTHON, "app.py"], port)
    base = f"http://127.0.0.1:{port}"
    try:
        headers, csrf = _login(base)
        st, raw, _ = _req(base, "POST", "/api/claims", _payload(),
                          headers={**headers, "X-GCS-CSRF": csrf})
        assert st == 201, raw
        cid = json.loads(raw)["claim_id"]
        from app.storage import ClaimStore
        try:
            routes = [
                "/api/claims?format=list", "/api/claims?scheme=cghs",
                "/api/claims?scheme=railway",
                "/api/claims?format=list&q=SYNTHETIC+SECURITY",
                f"/api/claims/{cid}", f"/api/claims/cghs/{cid}",
                f"/api/claims/cghs/{cid}/revisions",
                f"/api/claims/cghs/{cid}/revisions/1",
                f"/api/claims/cghs/{cid}/bill/pdf",
                f"/api/claims/cghs/{cid}/pdf/preview",
                f"/api/claims/railway/{cid}",
            ]
            for route in routes:
                st, raw, _ = _req(base, "GET", route)
                assert st == 401, (route, st)
                assert not any(t.encode() in raw for t in IDENTIFIERS)
            st, raw, _ = _req(base, "GET", f"/api/claims/cghs/{cid}", headers=headers)
            assert st == 200 and IDENTIFIERS[1].encode() in raw
            st, raw, _ = _req(base, "GET", f"/api/claims/railway/{cid}", headers=headers)
            assert st == 404 and IDENTIFIERS[0].encode() not in raw
            st, raw, _ = _req(base, "GET", f"/api/claims/cghs/{cid}/bill/pdf",
                              headers=headers)
            assert st == 200 and raw.startswith(b"%PDF")
            for method, route, body in (("POST", "/api/settings", {"top": 12}),
                                        ("POST", "/api/auth/logout", {}),
                                        ("DELETE", f"/api/claims/cghs/{cid}", None)):
                assert _req(base, method, route, body, headers=headers)[0] == 403
                assert _req(base, method, route, body,
                            headers={**headers, "X-GCS-CSRF": "bad"})[0] == 403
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


def test_nonempty_legacy_db_blocks_every_launcher_without_touching_data():
    db = ROOT / "claims.db"
    assert not db.exists(), "refusing to run with a pre-existing legacy claims.db"
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("CREATE TABLE claims (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO claims (name) VALUES ('SYNTHETIC LEGACY ONLY')")
        conn.commit()
    finally:
        conn.close()
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    try:
        for cmd in ([PYTHON, "app.py"], [PYTHON, "-m", "app.server"],
                    [PYTHON, "packaging/windows/entry.py"]):
            env = dict(os.environ, PYTHONPATH=str(ROOT),
                       GOVCLAIM_OWNER_PASSPHRASE=TEST_OWNER_PASSPHRASE)
            res = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True,
                                 text=True, timeout=20)
            assert res.returncode == 1
            assert "entrypoint boundary check failed" in res.stdout + res.stderr
            assert "claims.db" in res.stdout + res.stderr
            assert "SYNTHETIC LEGACY ONLY" not in res.stdout + res.stderr
        assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    finally:
        db.unlink()


# 3 — Independent session expiry semantics ---------------------------------
def test_idle_timeout_independent_of_absolute_ttl():
    clock = [1_000_000.0]
    srv, thread, base = _inproc_server(clock)
    try:
        headers, _ = _login(base)
        clock[0] += 60
        assert _req(base, "GET", "/api/claims?format=list", headers=headers)[0] == 200
        clock[0] += IDLE_TTL_SECONDS + 1  # 1861s elapsed, far below 28800s absolute
        assert _req(base, "GET", "/api/claims?format=list", headers=headers)[0] == 401
    finally:
        srv.shutdown(); srv.server_close(); thread.join(timeout=5)


def test_activity_refresh_and_absolute_expiry_are_distinct():
    clock = [2_000_000.0]
    srv, thread, base = _inproc_server(clock)
    try:
        t0 = clock[0]
        headers, _ = _login(base)
        for elapsed in range(300, ABSOLUTE_TTL_SECONDS - 400, 300):
            clock[0] = t0 + elapsed
            assert _req(base, "GET", "/api/claims?format=list",
                        headers=headers)[0] == 200
        assert clock[0] - t0 > IDLE_TTL_SECONDS
        clock[0] = t0 + ABSOLUTE_TTL_SECONDS - 100
        assert _req(base, "GET", "/api/claims?format=list", headers=headers)[0] == 200
        clock[0] = t0 + ABSOLUTE_TTL_SECONDS
        assert _req(base, "GET", "/api/claims?format=list", headers=headers)[0] == 401
    finally:
        srv.shutdown(); srv.server_close(); thread.join(timeout=5)


def test_logout_and_restart_invalidate_sessions():
    clock = [3_000_000.0]
    srv, thread, base = _inproc_server(clock)
    headers, csrf = _login(base)
    st, _, _ = _req(base, "POST", "/api/auth/logout", {},
                    headers={**headers, "X-GCS-CSRF": csrf})
    assert st == 200
    assert _req(base, "GET", "/api/claims?format=list", headers=headers)[0] == 401
    srv.shutdown(); srv.server_close(); thread.join(timeout=5)
    srv2, thread2, base2 = _inproc_server([4_000_000.0])
    try:
        headers2, _ = _login(base2)
        assert _req(base2, "GET", "/api/claims?format=list", headers=headers2)[0] == 200
    finally:
        srv2.shutdown(); srv2.server_close(); thread2.join(timeout=5)
    srv3, thread3, base3 = _inproc_server([4_000_000.0])
    try:
        assert _req(base3, "GET", "/api/claims?format=list", headers=headers2)[0] == 401
    finally:
        srv3.shutdown(); srv3.server_close(); thread3.join(timeout=5)


# 4 — All supported launchers share one boundary ----------------------------
def test_all_supported_launchers_share_secured_boundary():
    server_src = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    entry_src = (ROOT / "packaging" / "windows" / "entry.py").read_text(encoding="utf-8")
    spec_src = (ROOT / "packaging" / "windows" / "GovClaimStudio.spec").read_text()
    assert "verify_entrypoint_boundary" in server_src
    assert "from app.server import main" in entry_src
    assert "from app.server import main" in (ROOT / "app.py").read_text()
    assert "app.auth" in spec_src and "app.entry_guard" in spec_src
    start_bat = (ROOT / "packaging" / "windows" / "START_GOVCLAIM_STUDIO.bat").read_text()
    assert "original_legacy_app.py.txt" not in start_bat
    assert "original_legacy_app.zip" not in start_bat
