"""Phase 9.5 Section A focused test 1 — Admin PIN setup / verify /
change / lock-timeout (plus the session-only, no-default-PIN rules).

Synthetic inputs only; no patient data. The PIN file, settings file and
every other Phase 9.5 store are isolated in tmp paths via env overrides.
"""
from __future__ import annotations

import json
import os
import pathlib
import threading
import time
import urllib.error
import urllib.request

import pytest

from app import admin
from app.server import AppContext, create_server
from app.storage import ClaimStore

_dumps = json.dumps


@pytest.fixture(scope="module")
def isolated(tmp_path_factory):
    base = tmp_path_factory.mktemp("p95-admin")
    os.environ["GOVCLAIM_ADMIN_PATH"] = str(base / "admin_pin.json")
    os.environ["GOVCLAIM_ADMIN_PBKDF2_ITERS"] = "1000"   # fast tests
    os.environ.pop("GOVCLAIM_ADMIN_TIMEOUT", None)
    admin.reset_sessions()
    yield base
    admin.reset_sessions()
    for key in ("GOVCLAIM_ADMIN_PATH", "GOVCLAIM_ADMIN_PBKDF2_ITERS",
                "GOVCLAIM_ADMIN_TIMEOUT"):
        os.environ.pop(key, None)


def test_pin_setup_verify_change_and_lock_timeout(isolated):
    # -- setup: owner creates the FIRST pin (no default exists) ---------
    assert admin.pin_is_set() is False
    assert admin.verify_pin("0000") is False   # no PIN yet → False, no crash
    result = admin.setup_pin("7391", confirm="7391")
    assert result["pin_set"] is True
    assert admin.pin_is_set() is True

    # setup must refuse to run twice (never re-seeded, no overwrite)
    with pytest.raises(admin.AdminError):
        admin.setup_pin("1234", confirm="1234")

    # -- only the hash is stored; the PIN itself never touches disk -----
    record = json.loads(
        pathlib.Path(os.environ["GOVCLAIM_ADMIN_PATH"]).read_text())
    assert record["algo"] == "PBKDF2-HMAC-SHA256"
    assert record["iterations"] >= 1000
    assert "salt" in record and "hash" in record
    raw = json.dumps(record)
    assert "7391" not in raw                       # PIN never persisted
    assert admin.DEFAULT_TIMEOUT == 900            # documented default

    # -- verify ----------------------------------------------------------
    assert admin.verify_pin("7391") is True
    assert admin.verify_pin("7392") is False
    assert admin.verify_pin("") is False
    assert admin.verify_pin(None) is False

    # -- enable session (session-only, in-memory) ------------------------
    with pytest.raises(admin.AdminAuthError):
        admin.enable_session("0000")
    enabled = admin.enable_session("7391")
    token = enabled["token"]
    assert admin.session_active(token) is True
    assert admin.session_count() == 1
    # sessions live only in memory — the PIN file never stores tokens
    assert "token" not in record and "session" not in record

    # -- lock (locking the app disables Admin Mode) ----------------------
    assert admin.lock_session(token) is True
    assert admin.session_active(token) is False
    assert admin.session_count() == 0

    # -- inactivity auto-lock -------------------------------------------
    os.environ["GOVCLAIM_ADMIN_TIMEOUT"] = "0.3"
    token2 = admin.enable_session("7391")["token"]
    assert admin.session_active(token2) is True
    time.sleep(0.35)
    assert admin.session_active(token2) is False      # timed out → locked
    assert admin.session_count() == 0

    # -- change PIN (with confirmation) + old sessions invalidated --------
    os.environ.pop("GOVCLAIM_ADMIN_TIMEOUT", None)
    token3 = admin.enable_session("7391")["token"]
    with pytest.raises(admin.AdminAuthError):
        admin.change_pin("0000", "5522", confirm_new="5522")  # wrong current
    with pytest.raises(admin.AdminError):
        admin.change_pin("7391", "5522", confirm_new="9999")  # mismatch
    changed = admin.change_pin("7391", "5522", confirm_new="5522")
    assert changed["changed"] is True
    assert admin.verify_pin("7391") is False         # old PIN dead
    assert admin.verify_pin("5522") is True
    assert admin.session_active(token3) is False     # sessions reset
    record2 = json.loads(
        pathlib.Path(os.environ["GOVCLAIM_ADMIN_PATH"]).read_text())
    assert "5522" not in json.dumps(record2)         # still hash-only

    # -- no default PIN is ever offered ----------------------------------
    assert admin.pin_file().exists()
    src = pathlib.Path(admin.__file__).read_text(encoding="utf-8")
    assert '"2580"' not in src and "'2580'" not in src
    assert "default_pin" not in src                  # never a fallback


def test_admin_api_setup_enable_status_flow(isolated, tmp_path_factory):
    """Server wiring: /api/admin/status, setup, enable, lock — the API
    never returns the PIN or the hash."""
    # fresh PIN file: the module fixture already used the shared one
    os.environ["GOVCLAIM_ADMIN_PATH"] = str(
        tmp_path_factory.mktemp("p95-adm-api") / "admin_pin.json")
    admin.reset_sessions()
    ctx = AppContext()
    ctx.store = ClaimStore(base_dir=tmp_path_factory.mktemp("p95-adm-api-claims"))
    srv = create_server(port=0, ctx=ctx)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(path, body, token=None):
        data = _dumps(body).encode()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Admin-Token"] = token
        req = urllib.request.Request(base + path, data=data,
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def get(path, token=None):
        headers = {}
        if token:
            headers["X-Admin-Token"] = token
        req = urllib.request.Request(base + path, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    try:
        status, body = get("/api/admin/status")
        assert status == 200 and body["pin_set"] is False
        assert body["default_pin"] is None          # no default PIN

        status, body = post("/api/admin/setup",
                            {"pin": "4477", "confirm_pin": "4477"})
        assert status == 200 and body["setup"] is True
        # response never contains the PIN or a hash
        assert "4477" not in json.dumps(body)
        assert "hash" not in body and "salt" not in body

        status, body = post("/api/admin/enable", {"pin": "0000"})
        assert status == 403                        # wrong PIN refused
        status, body = post("/api/admin/enable", {"pin": "4477"})
        assert status == 200 and body["admin_active"] is True
        token = body["token"]

        status, body = get("/api/admin/status", token=token)
        assert status == 200 and body["admin_active"] is True

        status, body = post("/api/admin/lock", {}, token=token)
        assert status == 200 and body["admin_active"] is False
        status, body = get("/api/admin/status", token=token)
        assert body["admin_active"] is False        # locked token dead
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)
