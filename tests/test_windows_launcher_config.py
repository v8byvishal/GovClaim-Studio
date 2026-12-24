"""Regression checks for the Windows build config and one-click launcher."""
from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path

import pytest

from app.auth import CSRF_HEADER, OwnerAuth
from app.server import create_server
from tests.auth_helper import TEST_OWNER_PASSPHRASE

ROOT = Path(__file__).resolve().parents[1]
WIN = ROOT / "packaging" / "windows"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def test_requirements_build_has_no_invalid_nested_include():
    txt = _read(WIN / "requirements-build.txt")
    assert "pyinstaller" in txt.lower()
    for line in txt.splitlines():
        s = line.strip()
        if s.startswith("#") or not s:
            continue
        assert not s.startswith("-r "), (
            "nested -r include is resolved relative to packaging/windows/ "
            "and breaks fresh checkout builds")
    build = _read(WIN / "build_windows.bat")
    assert "-r requirements.txt" in build
    assert "-r packaging\\windows\\requirements-build.txt" in build


def test_spec_bundles_frozen_resources_and_both_executables():
    spec = _read(WIN / "GovClaimStudio.spec")
    for token in ("app/static", "data/fonts", "data/catalogue/cghs_rates.json",
                  'str(ROOT / "app.py"), "."',
                  '(str(ROOT / "reference" / "original_legacy_app.zip"), "reference")',
                  '"app.entry_guard"', '"app.extraction.review"', '"pdfplumber"',
                  'name="GovClaimStudio"', 'name="GovClaim Studio"',
                  "console=True", "console=False"):
        assert token in spec, token
    assert "COLLECT(\n    backend_exe,\n    launcher_exe," in spec
    assert "exclude_binaries=False" not in spec  # no self-extracting onefile
    assert "shutil.copytree(EXE_DIR, STAGE" in _read(WIN / "assemble.py")


def test_entry_guard_uses_resource_root_without_weakening_checks():
    from app import entry_guard
    src = _read(ROOT / "app" / "entry_guard.py")
    assert "from .paths import is_frozen, resource_root" in src
    assert "ROOT = resource_root()" in src
    assert entry_guard.LEGACY_ARCHIVE_SHA == (
        "0249b1e40bc4fc62f76ef27b77c66148d20e40906cd3c7ecc363301316b4dc40")
    assert entry_guard.PRESERVED_APP_PY_SHA == (
        "550d20f3e533b2c67272ac95341974009b0a6e54b6143b4d035a814ecce527d4")
    assert entry_guard.SECURE_LAUNCHER_SHA == (
        "854bf8a4082e30d24aaad41022fb2739ba163b79ddb6f3a20005363628367b75")
    entry_guard.verify_entrypoint_boundary("127.0.0.1")


def test_launcher_source_compiles_and_implements_safe_lifecycle():
    src = _read(WIN / "launcher.py")
    compile(src, str(WIN / "launcher.py"), "exec")
    for token in ('WinDLL("kernel32"', "CreateMutexW", "ERROR_ALREADY_EXISTS", "CREATE_NO_WINDOW",
                  '"GovClaimStudio.exe"', "/api/health", "READY_TIMEOUT",
                  "webbrowser.open", "Exit GovClaim Studio", "MB_YESNO",
                  "logs", "launcher.log", "backend.log", "taskkill",
                  '"/PID"', "WM_CLOSE", "WM_DESTROY", "_stop_backend"):
        assert token in src, token
    assert "ctypes.c_ssize_t" in src and "wintypes.LRESULT" not in src
    assert "taskkill /IM python" not in src
    assert "powershell" not in src.lower()


def test_batch_scripts_and_assembler_use_one_click_launcher():
    start = _read(WIN / "START_GOVCLAIM_STUDIO.bat")
    stop = _read(WIN / "STOP_GOVCLAIM_STUDIO.bat")
    assemble = _read(WIN / "assemble.py")
    assert '"GovClaim Studio.exe"' in start
    assert "GovClaimStudio.exe" in stop
    assert "python.exe" not in start.lower() and "python.exe" not in stop.lower()
    for txt in (start, stop):
        low = txt.lower()
        assert not any(x in low for x in ("powershell -", "pwsh ",
                                          "executionpolicy", "npm ", "docker "))
    assert '"GovClaim Studio.exe"' in assemble


def test_ui_has_exit_control_with_confirmation():
    ui = _read(ROOT / "app" / "static" / "index.html")
    assert 'id="exitapp"' in ui
    assert "Exit GovClaim Studio" in ui
    assert "window.confirm(" in ui
    assert "api('app/exit',{})" in ui


def test_app_exit_requires_owner_auth_and_csrf_and_stops_server():
    auth = OwnerAuth(passphrase=TEST_OWNER_PASSPHRASE)
    srv = create_server(port=0, auth=auth)
    host, port = srv.server_address[:2]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection(host, port, timeout=5)
        try:
            conn.request("POST", "/api/app/exit", "{}", {"Content-Type": "application/json"})
            r = conn.getresponse()
            r.read()
            assert r.status == 401  # authentication still enforced

            body = json.dumps({"passphrase": TEST_OWNER_PASSPHRASE})
            conn.request("POST", "/api/auth/login", body, {"Content-Type": "application/json"})
            r = conn.getresponse()
            login = json.loads(r.read())
            cookie = r.getheader("Set-Cookie").split(";")[0]
            assert r.status == 200 and login["authenticated"]

            conn.request("POST", "/api/app/exit", "{}",
                         {"Content-Type": "application/json", "Cookie": cookie})
            r = conn.getresponse()
            r.read()
            assert r.status == 403  # CSRF still enforced

            conn.request("POST", "/api/app/exit", "{}", {
                "Content-Type": "application/json", "Cookie": cookie,
                CSRF_HEADER: login["csrf_token"]})
            r = conn.getresponse()
            out = json.loads(r.read())
            assert r.status == 200 and out["status"] == "shutting_down"
        finally:
            conn.close()
        assert srv.ctx.shutdown_event.is_set()
        srv.shutdown()
        thread.join(timeout=5)
        assert not thread.is_alive()
    finally:
        if thread.is_alive():
            srv.shutdown()
            thread.join(timeout=5)
        srv.server_close()
