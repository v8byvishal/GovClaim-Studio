"""Phase 3.4 regression tests: entrypoint boundary, credential lifecycle, CSRF.

These cover the confirmed defects found while verifying alternate entrypoints:

* An unauthenticated plaintext ``claims.db`` from the preserved legacy
  ``app.py`` could coexist with the secure launcher.
* Weak/default-looking ``GOVCLAIM_OWNER_PASSPHRASE`` values were accepted.
* The session cookie's ``Max-Age`` tracked idle TTL instead of absolute TTL,
  cutting off active sessions before their idle window.
* ``/api/auth/logout`` accepted requests without a CSRF token.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import urllib.error
import urllib.request

import pytest

from app import entry_guard
from app.auth import (ABSOLUTE_TTL_SECONDS, CSRF_HEADER, IDLE_TTL_SECONDS,
                      MIN_PASSPHRASE_LENGTH, SESSION_COOKIE, WEAK_PASSPHRASES,
                      OwnerAuth)
from app.server import create_server
from tests.auth_helper import TEST_OWNER_PASSPHRASE


def _req(base, method, route, body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(base + route, data=data, method=method,
                                 headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers)


def _start_server(auth):
    srv = create_server(port=0, auth=auth)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, thread, "http://127.0.0.1:%d" % srv.server_address[1]


def _stop_server(srv, thread):
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


def _login(base):
    st, raw, headers = _req(base, "POST", "/api/auth/login",
                            {"passphrase": TEST_OWNER_PASSPHRASE})
    assert st == 200
    data = json.loads(raw)
    return {"Cookie": headers["Set-Cookie"].split(";")[0]}, data["csrf_token"], headers["Set-Cookie"]


# 1 — Legacy plaintext store / preserved checksum boundary -----------------
def test_entry_guard_blocks_legacy_plaintext_db(tmp_path, monkeypatch):
    db = tmp_path / "claims.db"
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("CREATE TABLE claims (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO claims (name) VALUES ('SYNTHETIC ALT ENTRY PATIENT')")
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(entry_guard, "LEGACY_DB", db)
    with pytest.raises(RuntimeError, match="unauthenticated plaintext claims.db"):
        entry_guard.verify_entrypoint_boundary("127.0.0.1")
    # Empty legacy table is harmless; a missing DB is harmless.
    conn = sqlite3.connect(str(db))
    conn.execute("DELETE FROM claims")
    conn.commit()
    conn.close()
    entry_guard.verify_entrypoint_boundary("127.0.0.1")
    db.unlink()
    entry_guard.verify_entrypoint_boundary("127.0.0.1")
    with pytest.raises(RuntimeError, match="127.0.0.1 only"):
        entry_guard.verify_entrypoint_boundary("0.0.0.0")
    monkeypatch.setattr(entry_guard, "PRESERVED_APP_PY_SHA", "0" * 64)
    with pytest.raises(RuntimeError, match="checksum changed"):
        entry_guard.verify_entrypoint_boundary("127.0.0.1")


# 2 — Weak / absent / empty credential lifecycle ---------------------------
@pytest.mark.parametrize("weak", sorted(WEAK_PASSPHRASES))
def test_weak_env_passphrases_rejected(weak):
    with pytest.raises(ValueError):
        OwnerAuth(passphrase=weak)


def test_short_passphrase_rejected():
    with pytest.raises(ValueError, match="at least"):
        OwnerAuth(passphrase="x" * (MIN_PASSPHRASE_LENGTH - 1))


@pytest.mark.parametrize("env_value", [None, ""])
def test_absent_or_empty_passphrase_generates_ephemeral(monkeypatch, env_value):
    if env_value is None:
        monkeypatch.delenv("GOVCLAIM_OWNER_PASSPHRASE", raising=False)
    else:
        monkeypatch.setenv("GOVCLAIM_OWNER_PASSPHRASE", env_value)
    a = OwnerAuth()
    b = OwnerAuth()
    assert a.generated_passphrase and b.generated_passphrase
    assert a.generated_passphrase != b.generated_passphrase
    assert len(a.generated_passphrase) >= MIN_PASSPHRASE_LENGTH
    assert a.login(a.generated_passphrase) is not None
    assert a.login(b.generated_passphrase) is None
    # The generated passphrase is never stored on disk or in a cookie/header.
    assert not (entry_guard.ROOT / "owner_passphrase.txt").exists()


def test_no_hardcoded_default_pin_accepts_login():
    auth = OwnerAuth(passphrase=TEST_OWNER_PASSPHRASE)
    for candidate in ("0000", "1234", "123456", "admin", "password", ""):
        assert auth.login(candidate) is None


# 3 — Cookie TTL, absolute expiry, idle refresh, restart/logout revocation --
def test_cookie_max_age_and_absolute_expiry():
    clock = [1_000_000.0]
    auth = OwnerAuth(passphrase=TEST_OWNER_PASSPHRASE, clock=lambda: clock[0])
    srv, thread, base = _start_server(auth)
    try:
        headers, csrf, set_cookie = _login(base)
        assert "Max-Age=%d" % ABSOLUTE_TTL_SECONDS in set_cookie
        assert "HttpOnly" in set_cookie and "SameSite=Strict" in set_cookie
        assert ABSOLUTE_TTL_SECONDS >= IDLE_TTL_SECONDS
        # Activity refreshes idle TTL but never absolute TTL.
        seconds = 60
        for _ in range(20):
            clock[0] += seconds
            st, _, _ = _req(base, "GET", "/api/claims?format=list", headers=headers)
            assert st == 200
        # Well past idle TTL with continuous activity, still inside absolute TTL.
        st, raw, _ = _req(base, "POST", "/api/settings", {"top": 14},
                          headers={**headers, CSRF_HEADER: csrf})
        assert st == 200
        clock[0] += ABSOLUTE_TTL_SECONDS
        st, _, _ = _req(base, "GET", "/api/claims?format=list", headers=headers)
        assert st == 401
    finally:
        _stop_server(srv, thread)


def test_logout_requires_valid_csrf():
    auth = OwnerAuth(passphrase=TEST_OWNER_PASSPHRASE)
    srv, thread, base = _start_server(auth)
    try:
        headers, csrf, _ = _login(base)
        st, _, _ = _req(base, "POST", "/api/auth/logout", {}, headers=headers)
        assert st == 403
        st, _, _ = _req(base, "POST", "/api/auth/logout", {},
                        headers={**headers, CSRF_HEADER: "wrong"})
        assert st == 403
        st, _, out = _req(base, "POST", "/api/auth/logout", {},
                          headers={**headers, CSRF_HEADER: csrf})
        assert st == 200 and "Max-Age=0" in out["Set-Cookie"]
        st, _, _ = _req(base, "GET", "/api/claims?format=list", headers=headers)
        assert st == 401
    finally:
        _stop_server(srv, thread)


def test_restart_invalidates_sessions():
    auth1 = OwnerAuth(passphrase=TEST_OWNER_PASSPHRASE)
    srv, thread, base = _start_server(auth1)
    try:
        headers, _, _ = _login(base)
    finally:
        _stop_server(srv, thread)
    auth2 = OwnerAuth(passphrase=TEST_OWNER_PASSPHRASE)
    srv2, thread2, base2 = _start_server(auth2)
    try:
        st, _, _ = _req(base2, "GET", "/api/claims?format=list", headers=headers)
        assert st == 401
    finally:
        _stop_server(srv2, thread2)


# 4 — Both supported launchers share the secured bootstrap -----------------
def test_supported_entrypoints_share_secured_main():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    entry = (root / "packaging" / "windows" / "entry.py").read_text()
    server = (root / "app" / "server.py").read_text()
    spec = (root / "packaging" / "windows" / "GovClaimStudio.spec").read_text()
    assert "app.server.main()" in entry or "main()" in entry
    assert "verify_entrypoint_boundary" in server
    assert "app.auth" in spec and "app.entry_guard" in spec
    assert "gcs_owner_session" not in (root / "app" / "static" / "index.html").read_text()
