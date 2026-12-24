r"""Genuine Windows installer end-to-end verification (per-user Inno Setup).

Exercises the REAL compiled GovClaim-Studio-Setup.exe on Windows x64:
  * fresh per-user install (no admin, no Python/Node/Docker)
  * Desktop + Start Menu shortcuts and HKCU uninstall registration
  * launch through the Desktop shortcut, backend readiness, browser request
  * owner auth + CSRF, CGHS ward rates (CN003 x 2 = 1,400.00), PDF.js
  * encrypted save + DPAPI key under %LOCALAPPDATA%\GovClaimStudio
  * in-app Exit stops backend and releases port 8765
  * relaunch with no port conflict or duplicate process
  * upgrade/reinstall preserves claims
  * uninstall removes application files + shortcuts but preserves claims
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("Windows installer E2E requires actual Windows",
                allow_module_level=True)

import winreg  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from app.auth import SESSION_COOKIE  # noqa: E402
from tests.railway_fixture import (BILL_NUMBER, PATIENT_NAME,  # noqa: E402
                                   build_railway_fixture_pdf)

SETUP = REPO / "dist" / "GovClaim-Studio-Setup.exe"
PORTABLE_ZIP = REPO / "dist" / "GovClaim-Studio-Windows-Portable.zip"
LOCALAPPDATA = Path(os.environ["LOCALAPPDATA"])
USER_DIR = LOCALAPPDATA / "GovClaimStudio"
APP_DIR = LOCALAPPDATA / "Programs" / "GovClaim Studio"
DESKTOP_LNK = Path(os.environ["USERPROFILE"]) / "Desktop" / "GovClaim Studio.lnk"
START_LNK = (Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" /
             "Start Menu" / "Programs" / "GovClaim Studio" / "GovClaim Studio.lnk")
BASE = "http://127.0.0.1:8765"
PASSPHRASE = "Synthetic-Installer-E2E-Pass-2026"
# The packaged backend reads this on first-launch owner setup; child
# processes launched by this test inherit it.
os.environ["GOVCLAIM_OWNER_PASSPHRASE"] = PASSPHRASE
CREATE_NO_WINDOW = 0x08000000
LOG = REPO / "dist" / "installer_e2e.log"


def _log(msg: str) -> None:
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(msg + "\n")
    print(msg, flush=True)


def _run(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def _setup_args(extra: list[str] | None = None) -> list[str]:
    return [str(SETUP), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
            "/SP-", f"/LOG={LOG}"] + (extra or [])


def _shortcut_target(lnk: Path) -> str:
    """Resolve a .lnk target via IShellLinkW COM (ctypes, no PowerShell)."""
    from ctypes import wintypes
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    ole32.CoInitialize(None)

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def guid(text: str) -> GUID:
        u = ctypes.create_unicode_buffer(text)
        g = GUID()
        assert ole32.CLSIDFromString(u, ctypes.byref(g)) == 0
        return g

    clsid = guid("{00021401-0000-0000-C000-000000000046}")
    iid_link = guid("{000214F9-0000-0000-C000-000000000046}")
    iid_persist = guid("{0000010B-0000-0000-C000-000000000046}")
    ptr = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1,
                                ctypes.byref(iid_link), ctypes.byref(ptr))
    assert hr == 0, f"CoCreateInstance failed: {hr}"
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    query = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p,
                               ctypes.c_void_p, ctypes.c_void_p)(vtbl[0])
    persist = ctypes.c_void_p()
    hr = query(ptr, ctypes.byref(iid_persist), ctypes.byref(persist))
    assert hr == 0, f"QueryInterface(IPersistFile) failed: {hr}"
    pvtbl = ctypes.cast(persist, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    # IPersistFile vtable: 0..2 = IUnknown, 3 = GetClassID, 4 = IsDirty, 5 = Load
    load = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p,
                              wintypes.LPCWSTR, wintypes.DWORD)(pvtbl[5])
    hr = load(persist, str(lnk), 0)  # STGM_READ
    assert hr == 0, f"IPersistFile::Load failed: {hr}"
    # IShellLinkW vtable: 0..2 = IUnknown, 3 = GetPath
    get_path = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p,
                                  wintypes.LPWSTR, ctypes.c_int,
                                  ctypes.c_void_p, wintypes.DWORD)(vtbl[3])
    buf = ctypes.create_unicode_buffer(2048)
    hr = get_path(ptr, buf, len(buf), None, 0)
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(pvtbl[2])(persist)
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])(ptr)
    ole32.CoUninitialize()
    assert hr == 0, f"IShellLinkW::GetPath failed: {hr}"
    return buf.value


def _uninstall_registry() -> dict[str, str] | None:
    root = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                          r"Software\Microsoft\Windows\CurrentVersion\Uninstall")
    i = 0
    try:
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                sub = winreg.OpenKey(root, name)
                display, _ = winreg.QueryValueEx(sub, "DisplayName")
                if display == "GovClaim Studio":
                    out = {}
                    for key in ("DisplayName", "DisplayVersion", "InstallLocation",
                                "UninstallString", "QuietUninstallString"):
                        try:
                            out[key], _ = winreg.QueryValueEx(sub, key)
                        except OSError:
                            pass
                    return out
            except OSError:
                continue
    finally:
        winreg.CloseKey(root)
    return None


def _uninstaller() -> Path | None:
    if not APP_DIR.is_dir():
        return None
    return next(APP_DIR.glob("unins*.exe"), None)


def _http(method: str, path: str, payload=None, headers=None, timeout=20):
    hdrs = dict(headers or {})
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, _decode_body(body), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        body = exc.read()
        return exc.code, _decode_body(body), dict(exc.headers)


def _decode_body(body: bytes):
    """Parse JSON API responses; static assets return their raw text."""
    if not body:
        return {}
    try:
        return json.loads(body)
    except Exception:
        return body.decode("utf-8", "replace")


def _login():
    st, body, hdrs = _http("POST", "/api/auth/login", {"passphrase": PASSPHRASE})
    assert st == 200 and body.get("authenticated") is True, (st, body)
    cookie = hdrs.get("Set-Cookie", "").split(";")[0]
    assert cookie.startswith(SESSION_COOKIE + "=")
    return {"Cookie": cookie, "X-GCS-CSRF": body["csrf_token"]}


def _listening() -> list[str]:
    out = _run(["netstat", "-ano", "-p", "TCP"], timeout=30)
    return [ln for ln in out.stdout.splitlines()
            if ":8765" in ln and "LISTENING" in ln]


def _wait_ready(timeout=90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            st, body, _ = _http("GET", "/api/health", timeout=2)
            if st == 200 and body.get("status") == "ok":
                return
        except Exception:
            pass
        time.sleep(0.5)
    tail = (USER_DIR / "logs" / "launcher.log")
    raise AssertionError("installed app backend did not become ready; "
                         f"launcher.log:\n{tail.read_text(encoding='utf-8', errors='replace')[-2000:]}")


def _wait_gone(timeout=45) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _listening():
            return
        time.sleep(0.5)
    raise AssertionError("port 8765 still listening after Exit")


def _wait_launcher_log(marker: str, timeout=20) -> str:
    path = USER_DIR / "logs" / "launcher.log"
    deadline = time.time() + timeout
    text = ""
    while time.time() < deadline:
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if marker in text:
                return text
        time.sleep(0.2)
    raise AssertionError(f"launcher.log missing {marker!r}; tail:\n{text[-1500:]}")


def _launch_via_desktop() -> subprocess.Popen:
    target = _shortcut_target(DESKTOP_LNK)
    assert target.lower() == str(APP_DIR / "GovClaim Studio.exe").lower(), target
    return subprocess.Popen([target], cwd=str(APP_DIR),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)


def _exit_via_app(auth: dict[str, str]) -> None:
    st, out, _ = _http("POST", "/api/app/exit", {}, headers=auth)
    assert st == 200 and out.get("status") == "shutting_down", (st, out)
    _wait_gone()


def _clean_before_test() -> None:
    """Remove only GovClaim Studio installer/test artefacts, never unrelated apps."""
    unins = _uninstaller()
    if unins:
        r = _run([str(unins), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])
        assert r.returncode == 0, (r.stdout, r.stderr)
    if APP_DIR.is_dir():
        shutil.rmtree(APP_DIR)
    for lnk in (DESKTOP_LNK, START_LNK):
        if lnk.is_file():
            lnk.unlink()
    # Fresh user data for first-install check (this is test-only synthetic data).
    if USER_DIR.is_dir():
        shutil.rmtree(USER_DIR)


@pytest.mark.skipif(not SETUP.is_file(), reason="compiled installer not present")
def test_windows_installer_end_to_end():
    """Full installer lifecycle on genuine Windows (no admin privileges)."""
    if LOG.is_file():
        LOG.unlink()
    _log("[installer-e2e] starting on Windows x64")
    assert PORTABLE_ZIP.is_file(), "portable fallback zip missing"
    _clean_before_test()

    # ---- 1. Fresh per-user install -------------------------------------
    r = _run(_setup_args(), timeout=300)
    assert r.returncode == 0, (r.stdout, r.stderr, LOG.read_text(errors="replace")[-2000:])
    _log("[check 1] fresh per-user install OK")
    assert (APP_DIR / "GovClaim Studio.exe").is_file()
    assert (APP_DIR / "GovClaimStudio.exe").is_file()
    for resource in ("_internal/app/static/index.html",
                     "_internal/app/static/vendor/pdfjs/pdf.min.js",
                     "_internal/data/catalogue/cghs_rates.json",
                     "_internal/app.py",
                     "_internal/reference/original_legacy_app.zip"):
        assert (APP_DIR / resource).is_file(), f"missing installed resource: {resource}"
    assert any((APP_DIR / "_internal/data/fonts").glob("*.ttf")), "bundled fonts missing"

    # ---- 2. Desktop + Start Menu shortcuts + uninstall registration ----
    assert DESKTOP_LNK.is_file(), "Desktop shortcut missing"
    assert START_LNK.is_file(), "Start Menu shortcut missing"
    assert _shortcut_target(DESKTOP_LNK).lower() == str(APP_DIR / "GovClaim Studio.exe").lower()
    assert _shortcut_target(START_LNK).lower() == str(APP_DIR / "GovClaim Studio.exe").lower()
    reg = _uninstall_registry()
    assert reg is not None and "GovClaim Studio" in reg.get("DisplayName", ""), reg
    assert "unins" in reg.get("UninstallString", "").lower(), reg
    assert _uninstaller() is not None, "uninstaller executable missing"
    _log("[check 2] shortcuts and HKCU uninstall entry OK")

    # ---- 3. First launch via Desktop shortcut; health + browser --------
    proc = _launch_via_desktop()
    try:
        _wait_ready()
        launcher_log = _wait_launcher_log("backend ready")
        _wait_launcher_log("default browser open requested")
        assert "CREATE_NO_WINDOW" not in launcher_log  # no console window message
        listening = _listening()
        assert listening and all("127.0.0.1:8765" in ln for ln in listening), listening
        assert not any("0.0.0.0:8765" in ln or "[::]:8765" in ln for ln in listening)
        # duplicate launch must be refused without a second backend
        dup = subprocess.Popen([str(APP_DIR / "GovClaim Studio.exe")],
                               cwd=str(APP_DIR), stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                               creationflags=CREATE_NO_WINDOW)
        try:
            assert dup.wait(timeout=20) == 0
        finally:
            if dup.poll() is None:
                dup.kill()
        assert len(_listening()) == 1, _listening()
        _log("[check 3] first launch, readiness, browser open, single instance OK")

        # ---- 4. Owner login + CSRF + resources + ward rates ------------
        with urllib.request.urlopen(BASE + "/", timeout=20) as resp:
            page = resp.read().decode("utf-8", "replace")
        assert 'data-s="CGHS"' in page and 'data-s="Railway"' in page
        assert 'id="exitapp"' in page
        for asset in ("/static/vendor/pdfjs/pdf.min.js",
                      "/static/vendor/pdfjs/pdf.worker.min.js"):
            st, _, _ = _http("GET", asset)
            assert st == 200
        auth = _login()
        for ward, col in (("general", "rate_general"),
                          ("semi", "rate_semi_private"),
                          ("private", "rate_private")):
            st, quote, _ = _http("POST", "/api/rates/quote",
                                 {"scheme": "cghs", "code": "CN003", "qty": "2",
                                  "ward": ward}, headers=auth)
            assert st == 200 and quote["status"] == "calculated", (st, quote)
            assert quote["ward_rate_column"] == col
            assert quote["ward_rate"] == "700.00" and quote["calculated_amount"] == "1,400.00"
        _log("[check 4] owner auth, CSRF, PDF.js, CN003 x 2 all wards OK")

        # ---- 5. PDF extraction + encrypted save ------------------------
        st, ext, _ = _http("POST", "/api/extract",
                           {"scheme": "railway",
                            "filename": "SYNTHETIC-INSTALLER-EXE.pdf",
                            "data": base64.b64encode(build_railway_fixture_pdf()).decode("ascii")},
                           headers=auth)
        assert st == 200 and ext["patient"]["patient_name"]["value"] == PATIENT_NAME
        assert ext["bill"]["bill_number"]["value"] == BILL_NUMBER
        payload = {
            "scheme": "cghs", "title": "Installer E2E CGHS", "ward_category": "semi",
            "patient": {"patient_name": "SYNTHETIC INSTALLER CGHS",
                        "uhid": "INST.UHID.1"},
            "bill": {"bill_number": "INST-BILL-A"}, "portal_raw": "",
        }
        st, saved, _ = _http("POST", "/api/claims", payload, headers=auth)
        assert st in (200, 201) and saved.get("saved") is True, (st, saved)
        cid = saved["claim_id"]
        claim_file = USER_DIR / "claims" / "cghs" / f"{cid}.json"
        assert claim_file.is_file() and "__gcs_enc" in claim_file.read_text(encoding="utf-8")
        assert (USER_DIR / "claim_key.bin").is_file()
        assert not (APP_DIR / "claim_key.bin").exists()
        _log("[check 5] encrypted save + DPAPI key outside install dir OK")

        # ---- 6. Exit via in-app control --------------------------------
        _exit_via_app(auth)
        assert proc.wait(timeout=30) == 0
        assert not (USER_DIR / "govclaim.pid").exists()
        tl = _run(["tasklist", "/FI", "IMAGENAME eq GovClaimStudio.exe"])
        assert "GovClaimStudio.exe" not in tl.stdout
        _log("[check 6] in-app Exit stopped backend and launcher OK")

        # ---- 7. Relaunch, data reopens, no duplicate/port conflict -----
        proc = _launch_via_desktop()
        try:
            _wait_ready()
            auth2 = _login()
            st, claim, _ = _http("GET", f"/api/claims/cghs/{cid}", headers=auth2)
            assert st == 200 and claim["patient"]["patient_name"] == "SYNTHETIC INSTALLER CGHS"
            _exit_via_app(auth2)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=20)
        _log("[check 7] relaunch + encrypted reopen + clean Exit OK")

        # ---- 8. Upgrade / reinstall preserves claims -------------------
        r = _run(_setup_args(), timeout=300)
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert (APP_DIR / "GovClaim Studio.exe").is_file()
        assert claim_file.is_file() and "__gcs_enc" in claim_file.read_text(encoding="utf-8")
        proc = _launch_via_desktop()
        try:
            _wait_ready()
            auth3 = _login()
            st, claim, _ = _http("GET", f"/api/claims/cghs/{cid}", headers=auth3)
            assert st == 200 and claim["patient"]["patient_name"] == "SYNTHETIC INSTALLER CGHS"
            _exit_via_app(auth3)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=20)
        _log("[check 8] upgrade/reinstall preserved encrypted claims OK")
    finally:
        if "proc" in locals() and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
        _run(["taskkill", "/IM", "GovClaimStudio.exe", "/T", "/F"], timeout=30)

    # ---- 9. Uninstaller removes app + shortcuts, preserves user data ----
    unins = _uninstaller()
    assert unins is not None
    r = _run([str(unins), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=300)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert not (APP_DIR / "GovClaim Studio.exe").exists(), "application files not removed"
    assert not DESKTOP_LNK.exists(), "Desktop shortcut not removed"
    assert not START_LNK.exists(), "Start Menu shortcut not removed"
    assert _uninstall_registry() is None, "HKCU uninstall entry not removed"
    assert claim_file.is_file() and "__gcs_enc" in claim_file.read_text(encoding="utf-8"), \
        "uninstall deleted encrypted claims"
    assert (USER_DIR / "claim_key.bin").is_file() and (USER_DIR / "logs").is_dir()
    _log("[check 9] uninstall removed app/shortcuts/registration and preserved user data OK")
    print("::notice::Windows installer E2E passed (9 checks); "
          f"setup_sha256={hashlib.sha256(SETUP.read_bytes()).hexdigest()} "
          f"setup_size={SETUP.stat().st_size}", flush=True)
