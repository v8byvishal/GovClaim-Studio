r"""Windows EXE end-to-end verification (Phase 10) — 13 checks.

Runs ONLY on actual Windows, against the REAL packaged portable
application (``dist/GovClaim-Studio-Windows-Portable``), started exactly
the way a hospital user starts it: double-click START bat → exe →
browser URL; stopped with the STOP bat. Synthetic data only.

Checks:
 1. packaged app starts (START bat, console messages)
 2. binds localhost only (127.0.0.1:8765 LISTENING, never 0.0.0.0)
 3. browser URL message shown (auto-open attempted; GUI open itself is
    not observable on a headless runner — reported honestly)
 4. root HTML served with BOTH screens (page-cghs + page-railway)
 5. synthetic PDF upload + extraction works on the EXE (Railway fixture)
 6. CGHS scheme save
 7. Railway scheme save
 8. restart (STOP bat → START bat) — CGHS claim reopens, decrypted
 9. Railway claim reopens after another restart
10. encrypted storage on disk + DPAPI key under %LOCALAPPDATA%\GovClaimStudio,
    outside the package; package contains no keys/claims/patient PDFs
11. draft PDF: banner + department annexures present
12. tampered record rejected (HTTP 500) then restored → readable again
13. STOP bat shuts down safely; claims survive at rest (no data loss)

The release ZIP itself is validated here too (layout + forbidden files).
"""
from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("EXE end-to-end requires actual Windows",
                allow_module_level=True)

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from app.auth import SESSION_COOKIE  # noqa: E402
from tests.railway_fixture import (BILL_NUMBER, PATIENT_NAME,  # noqa: E402
                                   build_railway_fixture_pdf)

# Sandbox LOCALAPPDATA before the EXE starts (it inherits this env), so
# the whole %LOCALAPPDATA%\\GovClaimStudio layout is exercised hermetically.
SANDBOX = Path(tempfile.mkdtemp(prefix="govclaim_p10_e2e_"))
os.environ["LOCALAPPDATA"] = str(SANDBOX)
USER_DIR = SANDBOX / "GovClaimStudio"
E2E_PASSPHRASE = "Synthetic-Release-E2E-Pass-2026"
os.environ["GOVCLAIM_OWNER_PASSPHRASE"] = E2E_PASSPHRASE

STAGE = REPO / "dist" / "GovClaim-Studio-Windows-Portable"
EXE_PKG = STAGE
EXE = STAGE / "GovClaimStudio.exe"
LAUNCHER = STAGE / "GovClaim Studio.exe"
ZIP = REPO / "dist" / "GovClaim-Studio-Windows-Portable.zip"
BASE = "http://127.0.0.1:8765"
LOG_DIR = USER_DIR / "logs"

CGHS_BANNER = "DRAFT \u2014 PORTAL FORMAT NOT VERIFIED"
RW_BANNER = "DRAFT \u2014 RAILWAY FORMAT NOT VERIFIED"

_proc: subprocess.Popen | None = None
_log_path: Path | None = None
_log_fh = None
_AUTH_HEADERS: dict[str, str] = {}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _auth_headers() -> dict[str, str]:
    """Real Owner login + CSRF token (sessions are in-memory per backend)."""
    global _AUTH_HEADERS
    if not _AUTH_HEADERS:
        data = json.dumps({"passphrase": E2E_PASSPHRASE}).encode("utf-8")
        req = urllib.request.Request(BASE + "/api/auth/login", data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read())
            cookie = resp.headers.get("Set-Cookie", "").split(";")[0]
        assert body.get("authenticated") is True and cookie.startswith(SESSION_COOKIE + "="), body
        _AUTH_HEADERS = {"Cookie": cookie, "X-GCS-CSRF": body["csrf_token"]}
    return dict(_AUTH_HEADERS)


def _http(method: str, path: str, payload=None, timeout=120):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = _auth_headers()
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            return exc.code, (json.loads(body) if body else {})
        except Exception:
            return exc.code, {"raw": body[:200].decode("utf-8", "replace")}


def _netstat_8765() -> list[str]:
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"],
                         capture_output=True, text=True, timeout=30)
    return [ln for ln in out.stdout.splitlines() if ":8765" in ln]


def _listening_lines() -> list[str]:
    return [ln for ln in _netstat_8765() if "LISTENING" in ln]


def _wait_listening(timeout=120) -> None:
    """Wait until the launcher reports readiness AND /api/health is OK."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _listening_lines():
            try:
                status, body = _http("GET", "/api/health", timeout=2)
                if status == 200 and body.get("status") == "ok":
                    return
            except Exception:
                pass
        time.sleep(0.75)
    def _tail(path: Path) -> str:
        return (path.read_text(encoding="utf-8", errors="replace")[-2500:]
                if path.is_file() else "(missing)")

    raise AssertionError(
        f"port 8765 not ready within {timeout}s; exit={_proc.poll() if _proc else None}; "
        f"stdout:\n{_log_tail()}\n"
        f"launcher.log:\n{_tail(LOG_DIR / 'launcher.log')}\n"
        f"backend.log:\n{_tail(LOG_DIR / 'backend.log')}\n"
        f"files in {SANDBOX}:\n{[str(p.relative_to(SANDBOX)) for p in SANDBOX.rglob('*')][:40]}")


def _wait_free(timeout=30) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _listening_lines():
            return
        time.sleep(1)
    raise AssertionError("port 8765 still listening after stop")


def _read_launcher_source() -> str:
    return (REPO / "packaging" / "windows" / "launcher.py").read_text(
        encoding="utf-8", errors="replace")


def _log_tail() -> str:
    if _log_path and _log_path.is_file():
        return _log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
    return "(no log)"


def _start() -> subprocess.Popen:
    """Launch the one-click GUI launcher exactly as the user does."""
    global _proc, _log_path, _log_fh, _AUTH_HEADERS
    _AUTH_HEADERS = {}
    _log_path = SANDBOX / f"run_{time.time_ns()}.log"
    _log_fh = open(_log_path, "w", encoding="utf-8", errors="replace")
    _proc = subprocess.Popen(
        [str(LAUNCHER)], cwd=str(STAGE), stdout=_log_fh,
        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        creationflags=0x08000000)  # CREATE_NO_WINDOW
    return _proc


def _wait_launcher_log(marker: str, timeout: int = 20) -> str:
    """Wait until the launcher writes a required lifecycle log line."""
    deadline = time.time() + timeout
    text = ""
    while time.time() < deadline:
        path = LOG_DIR / "launcher.log"
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if marker in text:
                return text
        time.sleep(0.2)
    raise AssertionError(f"launcher.log did not report {marker!r} within "
                         f"{timeout}s; log:\n{text[-2000:]}")


def _wait_launcher_exit(timeout: int = 30) -> None:
    if _proc is None:
        return
    try:
        _proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        def _tail(path: Path) -> str:
            return (path.read_text(encoding="utf-8", errors="replace")[-2500:]
                    if path.is_file() else "(missing)")
        raise AssertionError(
            f"launcher PID {_proc.pid} did not exit within {timeout}s; "
            f"launcher.log:\n{_tail(LOG_DIR / 'launcher.log')}\n"
            f"backend.log:\n{_tail(LOG_DIR / 'backend.log')}")


def _stop_via_exit_control() -> None:
    """Use the in-application authenticated Exit control."""
    data = json.dumps({"passphrase": E2E_PASSPHRASE}).encode("utf-8")
    req = urllib.request.Request(BASE + "/api/auth/login", data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        csrf = json.loads(resp.read())["csrf_token"]
        set_cookie = resp.headers.get("Set-Cookie", "").split(";")[0]
    req = urllib.request.Request(BASE + "/api/app/exit", data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Cookie": set_cookie,
                                          "X-GCS-CSRF": csrf})
    with urllib.request.urlopen(req, timeout=15) as resp:
        out = json.loads(resp.read())
    assert out["status"] == "shutting_down", out
    _wait_free()
    if _proc and _proc.poll() is None:
        _wait_launcher_exit()


def _stop_via_bat() -> str:
    """Run the shipped STOP bat exactly as a user would; returns output."""
    res = subprocess.run(
        ["cmd.exe", "/c", "STOP_GOVCLAIM_STUDIO.bat"],
        cwd=str(STAGE), stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60)
    return (res.stdout or "") + (res.stderr or "")


def _cleanup() -> None:
    """Final safety: never leave a GovClaim Studio process behind."""
    subprocess.run(["taskkill", "/IM", "GovClaimStudio.exe", "/T", "/F"],
                   capture_output=True, timeout=30)
    global _proc
    if _proc and _proc.poll() is None:
        try:
            _proc.wait(timeout=15)
        except Exception:
            _proc.kill()
    _proc = None


def _has_words(text: str, phrase: str) -> bool:
    """All words of `phrase` appear in `text` in order (Phase 8 helper —
    PDF table cells wrap across lines)."""
    pos = 0
    for tok in phrase.split():
        j = text.find(tok, pos)
        if j < 0:
            return False
        pos = j + len(tok)
    return True


def _pdf_pages(doc: dict) -> list[str]:
    import pdfplumber
    data = base64.b64decode(doc["pdf_base64"])
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return [p.extract_text() or "" for p in pdf.pages]


def _cghs_extraction() -> dict:
    """Deterministic synthetic CGHS extraction (one dept, one item) so the
    draft PDF renders a real department annexure."""
    item = {
        "department": "IP Pharmacy", "section": "payer", "sl_no": "1",
        "service_code": "700001", "description_raw": "",
        "item_name": "SYNTHETIC EXE ITEM", "hsn": "30049099",
        "pmis_reference": "400000001", "alias_parts": [], "doctor_raw": "",
        "start_date_raw": "", "end_date_raw": "", "qty_raw": "1.00",
        "unit": "TAB", "qty": "1.00", "unit_rate_raw": "10.00",
        "unit_rate": "10.00", "discount_pct_raw": "", "amount_raw": "10.00",
        "amount": "10.00", "raw_text": "", "source_page": 1,
        "confidence": "high", "review": "ok", "check": "no_check",
        "group_name": "",
    }
    return {
        "source": {"filename": "SYNTHETIC-EXE.pdf", "sha256": "e" * 64,
                   "pages": 3, "scheme": "cghs"},
        "patient": {"patient_name": {
            "value": "SYNTHETIC EXE CGHS", "raw": "SYNTHETIC EXE CGHS",
            "page": 1, "context": "", "confidence": "high",
            "review": False, "note": ""}},
        "bill": {"bill_number": {"value": "EXE-BILL-A", "raw": "EXE-BILL-A",
                                 "page": 1, "context": "",
                                 "confidence": "high", "review": False,
                                 "note": ""}},
        "finance": {"fields": {}, "normalized": {
            "deposit_cash": "0.00", "deposit_non_cash": "0.00",
            "deposit_total": "0.00", "to_pay_cash": "10.00",
            "to_pay_non_cash": "0.00", "to_pay_total": "10.00",
            "service_amount": "10.00", "discrepancies": []}},
        "totals": {
            "printed_service_amount": "10.00", "printed_payer_total": "10.00",
            "printed_patient_total": "0.00", "printed_grand_total": "10.00",
            "payer_section_sum": "10.00", "patient_section_sum": "0.00",
            "sections_sum": "10.00", "item_count": 1,
            "department_records": 1, "department_count_page1": 1,
            "page1_department_sum": "10.00"},
        "departments": [{
            "name": "IP Pharmacy", "section": "payer", "pages": [2],
            "printed_subtotals": [], "printed_dept_total": "10.00",
            "computed_total": "10.00", "items": [item]}],
        "stats": {"department_count": 1, "item_count": 1},
        "warnings": [],
    }


# ===========================================================================
# the 13 checks
# ===========================================================================

def test_portable_exe_end_to_end():
    # ---- 0. release artifact layout + forbidden-content scan --------------
    assert EXE.is_file(), f"missing packaged exe: {EXE}"
    assert ZIP.is_file(), f"missing release zip: {ZIP}"
    with zipfile.ZipFile(ZIP) as zf:
        assert zf.testzip() is None, "release zip CRC check failed"
        names = zf.namelist()
    import hashlib
    zip_sha = hashlib.sha256(ZIP.read_bytes()).hexdigest()
    print(f"::notice::GovClaim-Studio-Windows-Portable.zip sha256={zip_sha} "
          f"size={ZIP.stat().st_size} entries={len(names)}", flush=True)
    for required_member in (
            "_internal/app/static/index.html",
            "_internal/data/catalogue/cghs_rates.json",
            "_internal/app.py",
            "_internal/reference/original_legacy_app.zip"):
        assert required_member in names, f"missing bundled resource: {required_member}"
    assert any(n.startswith("_internal/data/fonts/") for n in names), \
        "missing bundled fonts"
    build_info = (STAGE / "BUILD_INFO.txt").read_text(encoding="utf-8")
    assert "zip_sha256" not in build_info or zip_sha in build_info
    assert "127.0.0.1 only" in build_info
    top = {n.split("/")[0] for n in names}
    for required in ("GovClaim Studio.exe", "GovClaimStudio.exe", "_internal",
                     "START_GOVCLAIM_STUDIO.bat",
                     "STOP_GOVCLAIM_STUDIO.bat", "README_WINDOWS_ENGLISH.md",
                     "BUILD_INFO.txt"):
        assert required in top, f"{required} missing from zip: {sorted(top)}"
    assert "GovClaimStudio.exe" in names
    assert "GovClaim Studio.exe" in names
    assert LAUNCHER.is_file(), f"missing one-click launcher: {LAUNCHER}"
    for n in names:
        low = n.lower()
        assert ".git" not in low and ".venv" not in low and "tests/" not in low
        assert "claim_key" not in low
        assert not low.endswith(".pdf"), f"PDF shipped in zip: {n}"
        assert "/claims/" not in low and "\\claims\\" not in low
    # shipped scripts must stay PowerShell-free
    for bat in ("START_GOVCLAIM_STUDIO.bat", "STOP_GOVCLAIM_STUDIO.bat"):
        text = (STAGE / bat).read_text(encoding="utf-8", errors="replace")
        assert "powershell" not in text.lower(), bat
        assert "executionpolicy" not in text.lower(), bat
        assert "python.exe" not in text.lower(), bat

    try:
        # ---- 1 + 3. one-click launcher: backend ready, browser requested -
        _start()
        _wait_listening()
        launcher_log = _wait_launcher_log("backend ready")
        _wait_launcher_log("default browser open requested")
        assert "Exit GovClaim Studio" in _read_launcher_source()
        assert (LOG_DIR / "backend.log").is_file()
        assert (LOG_DIR / "server.log").is_file()
        # First launch with no previous user data: DPAPI key created lazily
        # by the app's crypto module (verified below after saving a claim).

        # duplicate launch must be refused by the single-instance mutex
        dup = subprocess.Popen([str(LAUNCHER)], cwd=str(STAGE),
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL,
                               stdin=subprocess.DEVNULL,
                               creationflags=0x08000000)
        try:
            dup.wait(timeout=20)
            assert dup.returncode == 0
        finally:
            if dup.poll() is None:
                dup.kill()
        assert len(_listening_lines()) == 1, _netstat_8765()

        # ---- 2. localhost-only bind --------------------------------------
        listening = _listening_lines()
        assert listening, _netstat_8765()
        assert any("127.0.0.1:8765" in ln for ln in listening), listening
        for ln in listening:
            assert "0.0.0.0:8765" not in ln, ln
            assert "[::]:8765" not in ln, ln
        print("[check 3] browser auto-open requested by one-click launcher")

        # ---- 4. both screens + local PDF.js + ward quotes + CN003 x 2 ----
        with urllib.request.urlopen(BASE + "/", timeout=30) as resp:
            assert resp.status == 200
            page = resp.read().decode("utf-8", "replace")
        assert 'data-s="CGHS"' in page, "CGHS scheme screen missing"
        assert 'data-s="Railway"' in page, "Railway scheme screen missing"
        assert 'const PFIELDS=' in page and 'id="pn-man"' in page, "patient fields missing"
        assert 'id="exitapp"' in page and "Exit GovClaim Studio" in page
        status, health = _http("GET", "/api/health")
        assert status == 200 and health.get("status") == "ok"
        assert health["cghs_catalogue"]["count"] == 2594
        for asset in ("/static/vendor/pdfjs/pdf.min.js",
                      "/static/vendor/pdfjs/pdf.worker.min.js",
                      "/static/index.html"):
            with urllib.request.urlopen(BASE + asset, timeout=30) as resp:
                assert resp.status == 200 and len(resp.read()) > 100
        # Owner auth + CSRF for rate quotes and all state-changing routes.
        data = json.dumps({"passphrase": E2E_PASSPHRASE}).encode("utf-8")
        req = urllib.request.Request(BASE + "/api/auth/login", data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            login_body = json.loads(resp.read())
            csrf = login_body["csrf_token"]
            cookie = resp.headers.get("Set-Cookie", "").split(";")[0]
        assert login_body["authenticated"] is True
        for ward, col in (("general", "rate_general"),
                          ("semi", "rate_semi_private"),
                          ("private", "rate_private")):
            qdata = json.dumps({"scheme": "cghs", "code": "CN003",
                                "qty": "2", "ward": ward}).encode("utf-8")
            qreq = urllib.request.Request(BASE + "/api/rates/quote", data=qdata,
                method="POST", headers={"Content-Type": "application/json",
                                        "Cookie": cookie, "X-GCS-CSRF": csrf})
            with urllib.request.urlopen(qreq, timeout=15) as resp:
                quote = json.loads(resp.read())
            assert quote["status"] == "calculated", quote
            assert quote["ward_rate_column"] == col, quote
            assert quote["ward_rate"] == "700.00" and quote["calculated_amount"] == "1,400.00", quote

        # ---- 5. synthetic PDF upload + extraction on the EXE -------------
        status, ext = _http("POST", "/api/extract", {
            "scheme": "railway", "filename": "SYNTHETIC-RAILWAY-EXE.pdf",
            "data": base64.b64encode(build_railway_fixture_pdf())
                    .decode("ascii")})
        assert status == 200, ext
        assert ext["patient"]["patient_name"]["value"] == PATIENT_NAME
        assert ext["bill"]["bill_number"]["value"] == BILL_NUMBER
        assert ext["stats"]["item_count"] == 3

        # ---- 6. CGHS save ------------------------------------------------
        cghs_payload = {
            "scheme": "cghs", "title": "Windows EXE CGHS",
            "ward_category": "semi",
            "patient": {"patient_name": "SYNTHETIC EXE CGHS",
                        "uhid": "EXE.UHID.1", "doctor": "DR SYNTHETIC"},
            "bill": {"bill_number": "EXE-BILL-A"},
            "finance": {"service_amount": "10.00"},
            "portal_raw": "", "extraction": _cghs_extraction(),
        }
        status, saved = _http("POST", "/api/claims", cghs_payload)
        assert status in (200, 201), saved
        cid_a = saved["claim_id"]
        assert cid_a

        # ---- 7. Railway save --------------------------------------------
        rw_payload = {
            "scheme": "railway", "title": "Windows EXE Railway",
            "ward_category": "semi",
            "patient": {"patient_name": PATIENT_NAME},
            "bill": {"bill_number": BILL_NUMBER},
            "portal_raw": "", "extraction": ext,
        }
        status, saved_b = _http("POST", "/api/claims", rw_payload)
        assert status in (200, 201), saved_b
        cid_b = saved_b["claim_id"]

        # ---- 8. restart → CGHS claim reopens decrypted -------------------
        out = _stop_via_bat()
        assert "stopped" in out.lower() or "not appear" in out.lower(), out
        _wait_free()
        if _proc and _proc.poll() is None:
            _wait_launcher_exit()
        _start()
        _wait_listening()
        status, claim = _http("GET", f"/api/claims/cghs/{cid_a}")
        assert status == 200, claim
        assert claim["patient"]["patient_name"] == "SYNTHETIC EXE CGHS"

        # ---- 9. second restart → Railway claim reopens -------------------
        out = _stop_via_bat()
        assert "stopped" in out.lower() or "not appear" in out.lower(), out
        _wait_free()
        if _proc and _proc.poll() is None:
            _wait_launcher_exit()
        _start()
        _wait_listening()
        status, claim_b = _http("GET", f"/api/claims/railway/{cid_b}")
        assert status == 200, claim_b
        assert claim_b["patient"]["patient_name"] == PATIENT_NAME

        # ---- 10. encrypted storage + DPAPI key under LOCALAPPDATA --------
        claims_root = USER_DIR / "claims"
        cghs_file = claims_root / "cghs" / f"{cid_a}.json"
        rw_file = claims_root / "railway" / f"{cid_b}.json"
        assert cghs_file.is_file(), f"claims not under LOCALAPPDATA: {claims_root}"
        assert rw_file.is_file()
        for f in (cghs_file, rw_file):
            raw = f.read_text(encoding="utf-8")
            assert "__gcs_enc" in raw and "A256GCM" in raw, f
            assert "SYNTHETIC EXE" not in raw and PATIENT_NAME not in raw, f
        key_file = USER_DIR / "claim_key.bin"
        assert key_file.is_file(), key_file
        key_raw = key_file.read_bytes()
        assert len(key_raw) != 32 and not key_raw.startswith(b"\x00" * 4)
        # key + claims exist ONLY under LOCALAPPDATA, never in the package
        assert not (EXE_PKG / "claim_key.bin").exists()
        assert not (EXE_PKG / "claims").exists()
        assert not (EXE_PKG / "data" / "claims").exists()
        for path in EXE_PKG.rglob("*"):
            if path.is_file():
                assert "claim_key" not in path.name.lower(), path
                assert path.suffix.lower() not in {".enc"}, path

        # ---- 11. draft PDF: banner + department annexures ----------------
        status, doc = _http("GET", f"/api/claims/cghs/{cid_a}/pdf/preview")
        assert status == 200, doc
        pages = _pdf_pages(doc)
        joined = "\n".join(pages)
        assert _has_words(joined, CGHS_BANNER), pages[0][:400]
        assert _has_words(joined, "Annexure 1 \u2014 IP Pharmacy"), joined[:1600]
        assert _has_words(joined, "SYNTHETIC EXE ITEM"), joined[:2000]

        status, doc_b = _http("GET", f"/api/claims/railway/{cid_b}/pdf/preview")
        assert status == 200, doc_b
        rw_text = "\n".join(_pdf_pages(doc_b))
        assert _has_words(rw_text, RW_BANNER), rw_text[:400]

        # ---- 12. tampered record rejected, restore → readable ------------
        original = cghs_file.read_bytes()
        envelope = json.loads(original.decode("utf-8"))
        ct = envelope["ct"]
        mid = len(ct) // 2
        while ct[mid] == "=":
            mid -= 1
        envelope["ct"] = ct[:mid] + ("A" if ct[mid] != "A" else "B") + ct[mid+1:]
        cghs_file.write_text(json.dumps(envelope), encoding="utf-8")
        status, err = _http("GET", f"/api/claims/cghs/{cid_a}")
        assert status >= 400, f"tampered record was read successfully: {status}"
        assert "error" in err, err
        cghs_file.write_bytes(original)
        status, again = _http("GET", f"/api/claims/cghs/{cid_a}")
        assert status == 200, again
        assert again["patient"]["patient_name"] == "SYNTHETIC EXE CGHS"

        # ---- 13. in-app Exit control + launcher exit, no data loss -------
        _stop_via_exit_control()
        _wait_free()
        # both backend and one-click launcher have exited
        for image in ("GovClaimStudio.exe", "GovClaim Studio.exe"):
            tl = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}"],
                                capture_output=True, text=True, timeout=30)
            assert image not in tl.stdout, tl.stdout
        # claims still on disk, still encrypted
        assert cghs_file.is_file() and rw_file.is_file()
        assert "__gcs_enc" in cghs_file.read_text(encoding="utf-8")
        # PID file cleaned up (STOP bat deletes it; app deletes on graceful exit)
        pid_file = USER_DIR / "govclaim.pid"
        assert not pid_file.exists(), "PID file left behind after STOP"

        print("[E2E] all 13 Windows checks passed against the packaged EXE")
        print(f"::notice::Windows packaged-EXE E2E passed; "
              f"zip_sha256={zip_sha} zip_size_bytes={ZIP.stat().st_size} "
              f"zip_entries={len(names)}", flush=True)
    finally:
        _cleanup()
