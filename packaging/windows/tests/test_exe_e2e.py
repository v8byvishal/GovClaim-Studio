r"""Windows EXE end-to-end verification (Phase 10) — 17 checks.

Runs ONLY on actual Windows, against the REAL packaged portable
application (``dist/GovClaim-Studio-Windows-Portable``), started exactly
the way a hospital user starts it: double-click START bat → exe →
browser URL; stopped with the STOP bat. Synthetic data only.

Checks 1–13 (original Phase 10):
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

Checks 14–17 (Phase 9.5/9.6 functionality inside the packaged EXE):
14. admin status (no default PIN), letterhead settings, rate overrides,
    local rates, Railway custom codes — all served by the bundle
15. Standard Government Bill JSON + PDF (Sections A–E, official_format
    False, PDF renders)
16. patient correction (reason required) + undo; extraction snapshot
    never overwritten
17. hospital-format profile propose → approve → list; store lands under
    %LOCALAPPDATA% and never inside the package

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

from tests.railway_fixture import (BILL_NUMBER, PATIENT_NAME,  # noqa: E402
                                   build_railway_fixture_pdf)

# Sandbox LOCALAPPDATA before the EXE starts (it inherits this env), so
# the whole %LOCALAPPDATA%\\GovClaimStudio layout is exercised hermetically.
SANDBOX = Path(tempfile.mkdtemp(prefix="govclaim_p10_e2e_"))
os.environ["LOCALAPPDATA"] = str(SANDBOX)
USER_DIR = SANDBOX / "GovClaimStudio"

STAGE = REPO / "dist" / "GovClaim-Studio-Windows-Portable"
EXE_PKG = STAGE / "GovClaimStudio"
EXE = EXE_PKG / "GovClaimStudio.exe"
ZIP = REPO / "dist" / "GovClaim-Studio-Windows-Portable.zip"
BASE = "http://127.0.0.1:8765"

CGHS_BANNER = "DRAFT \u2014 PORTAL FORMAT NOT VERIFIED"
RW_BANNER = "DRAFT \u2014 RAILWAY FORMAT NOT VERIFIED"

_proc: subprocess.Popen | None = None
_log_path: Path | None = None
_log_fh = None


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _http(method: str, path: str, payload=None, timeout=120):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {})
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


def _wait_listening(timeout=90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _listening_lines():
            time.sleep(1.5)   # let serve_forever() enter its loop
            return
        time.sleep(2)
    raise AssertionError(
        f"port 8765 not listening within {timeout}s; "
        f"log tail:\n{_log_tail()}")


def _wait_free(timeout=30) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _listening_lines():
            return
        time.sleep(1)
    raise AssertionError("port 8765 still listening after stop")


def _log_tail() -> str:
    if _log_path and _log_path.is_file():
        return _log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
    return "(no log)"


def _start() -> subprocess.Popen:
    global _proc, _log_path, _log_fh
    _log_path = SANDBOX / f"run_{time.time_ns()}.log"
    _log_fh = open(_log_path, "w", encoding="utf-8", errors="replace")
    _proc = subprocess.Popen(
        ["cmd.exe", "/c", "START_GOVCLAIM_STUDIO.bat"],
        cwd=str(STAGE), stdout=_log_fh, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL)
    return _proc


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
        names = zf.namelist()
    top = {n.split("/")[0] for n in names}
    for required in ("GovClaimStudio", "START_GOVCLAIM_STUDIO.bat",
                     "STOP_GOVCLAIM_STUDIO.bat", "README_WINDOWS_ENGLISH.md",
                     "BUILD_INFO.txt"):
        assert required in top, f"{required} missing from zip: {sorted(top)}"
    assert any(n.startswith("GovClaimStudio/GovClaimStudio.exe")
               for n in names)
    for n in names:
        low = n.lower()
        assert ".git" not in low and ".venv" not in low and "tests/" not in low
        assert "claim_key" not in low
        assert not low.endswith(".pdf"), f"PDF shipped in zip: {n}"
        assert "/claims/" not in low and "\\claims\\" not in low
    # shipped scripts must stay PowerShell-free (comments may MENTION
    # PowerShell to say it is not used — only executable lines count)
    for bat in ("START_GOVCLAIM_STUDIO.bat", "STOP_GOVCLAIM_STUDIO.bat"):
        text = (STAGE / bat).read_text(encoding="utf-8", errors="replace")
        code_lines = [
            ln for ln in text.splitlines()
            if ln.strip()
            and not ln.strip().lower().startswith(("rem", "::"))]
        code = "\n".join(code_lines).lower()
        assert "powershell" not in code, f"{bat} invokes PowerShell"
        assert "pwsh" not in code, f"{bat} invokes PowerShell"
        assert "executionpolicy" not in code, bat
        assert "python.exe" not in code, f"{bat} launches Python"

    try:
        # ---- 1 + 3. start via START bat; console messages ----------------
        _start()
        _wait_listening()
        log = _log_tail()
        assert "GovClaim Studio" in log or "127.0.0.1" in log, log[-800:]
        assert f"{BASE}/" in log, f"browser URL not shown:\n{log[-800:]}"
        # honest note: auto-open failure would print this line; absence
        # means webbrowser.open did not raise (GUI open not observable
        # on a headless runner)
        auto_open_failed = "Could not open a browser automatically" in log

        # ---- 2. localhost-only bind --------------------------------------
        listening = _listening_lines()
        assert listening, _netstat_8765()
        assert any("127.0.0.1:8765" in ln for ln in listening), listening
        for ln in listening:
            assert "0.0.0.0:8765" not in ln, ln
            assert "[::]:8765" not in ln, ln
        print(f"[check 3] browser auto-open reported failure: "
              f"{auto_open_failed}")

        # ---- 4. both screens in the served HTML --------------------------
        with urllib.request.urlopen(BASE + "/", timeout=30) as resp:
            assert resp.status == 200
            page = resp.read().decode("utf-8", "replace")
        assert 'id="page-cghs"' in page, "CGHS screen missing"
        assert 'id="page-railway"' in page, "Railway screen missing"
        assert "rwPatientName" in page, "Railway fields missing"
        status, health = _http("GET", "/api/health")
        assert status == 200 and health.get("status") == "ok"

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
        _start()
        _wait_listening()
        status, claim = _http("GET", f"/api/claims/cghs/{cid_a}")
        assert status == 200, claim
        assert claim["patient"]["patient_name"] == "SYNTHETIC EXE CGHS"

        # ---- 9. second restart → Railway claim reopens -------------------
        out = _stop_via_bat()
        assert "stopped" in out.lower() or "not appear" in out.lower(), out
        _wait_free()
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
        # with departments present the document renders "Annexure 1 — <dept>"
        # pages (the bare "Annexures — department-wise line items" header
        # only appears when no extraction is attached)
        assert _has_words(joined, "Annexure 1 IP Pharmacy"), joined[:900]
        assert _has_words(joined, "SYNTHETIC EXE ITEM"), joined[:1200]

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

        # ---- 14. Phase 9.5 surfaces served by the bundle ----------------
        status, admin = _http("GET", "/api/admin/status")
        assert status == 200, admin
        assert admin.get("default_pin") is None, admin   # no default PIN
        status, settings = _http("GET", "/api/settings")
        assert status == 200, settings
        lh = settings.get("letterhead") or {}
        assert lh.get("top") == 14 and lh.get("bottom") == 18, lh
        status, ovr = _http("GET", "/api/rate-overrides?scheme=cghs")
        assert status == 200 and "overrides" in ovr, ovr
        status, lr = _http("GET", "/api/local-rates?scheme=cghs")
        assert status == 200 and "entries" in lr, lr
        status, cc = _http("GET", "/api/railway/custom-codes")
        assert status == 200 and "codes" in cc, cc

        # ---- 15. Standard Government Bill on the packaged EXE -----------
        status, sb = _http("GET",
                           f"/api/claims/railway/{cid_b}/standard-bill")
        assert status == 200, sb
        sb_bill = sb.get("bill") or {}
        assert sb_bill.get("official_format") is False, sb_bill.get(
            "official_format")
        assert len(sb_bill.get("section_a") or []) == 11, \
            len(sb_bill.get("section_a") or [])
        status, sbpdf = _http("GET",
                              f"/api/claims/railway/{cid_b}/pdf/standard")
        assert status == 200, sbpdf
        sb_raw = base64.b64decode(sbpdf["pdf_base64"])
        assert sb_raw.startswith(b"%PDF"), sb_raw[:16]
        assert sbpdf.get("pages", 0) >= 1, sbpdf.get("pages")

        # ---- 16. patient correction + undo (snapshot preserved) ----------
        status, corr = _http(
            "POST", f"/api/claims/railway/{cid_b}/corrections/patient",
            {"field": "patient_name", "value": "CORRECTED EXE PATIENT",
             "reason": "Phase 10 e2e correction check", "user": "e2e"})
        assert status == 201, corr
        status, claim_c = _http("GET", f"/api/claims/railway/{cid_b}")
        assert status == 200, claim_c
        snap = (claim_c.get("extraction") or {}).get("primary") or {}
        assert snap.get("patient_name", {}).get("value") == PATIENT_NAME, \
            snap.get("patient_name")
        status, undone = _http(
            "POST", f"/api/claims/railway/{cid_b}/corrections/undo",
            {"field": "patient_name"})
        assert status == 200, undone
        status, claim_d = _http("GET", f"/api/claims/railway/{cid_b}")
        kept = [c for c in claim_d.get("corrections") or []
                if c.get("field") == "patient_name"]
        assert kept and kept[0].get("reversed") is True, kept

        # ---- 17. format profiles: propose → approve → list --------------
        status, prop = _http(
            "POST", "/api/formats/profiles/propose",
            {"hospital": "SYNTHETIC E2E HOSPITAL",
             "signature": "e2e0e2e0e2e0e2e0",
             "column_maps": {"service_name": "Item"},
             "notes": "Phase 10 e2e"})
        assert status == 201, prop
        prof_id = prop["profile"]["id"]
        assert prop["profile"]["status"] == "pending"
        status, appr = _http("POST", "/api/formats/profiles/approve",
                             {"id": prof_id, "user": "e2e"})
        assert status == 200 and appr["profile"]["status"] == "approved", \
            appr
        status, listing = _http("GET", "/api/formats/profiles")
        assert status == 200, listing
        assert any(r.get("id") == prof_id and r.get("status") == "approved"
                   for r in listing.get("profiles", [])), listing
        # profile store is writable user data: LOCALAPPDATA, not the package
        assert (USER_DIR / "hospital_profiles.json").is_file(), \
            list(USER_DIR.glob("*"))
        assert not (EXE_PKG / "data" / "hospital_profiles.json").exists()
        assert not (STAGE / "data" / "hospital_profiles.json").exists()

        # ---- 13. safe shutdown, no data loss at rest ---------------------
        out = _stop_via_bat()
        assert "stopped" in out.lower() or "not appear" in out.lower(), out
        _wait_free()
        # process gone
        tl = subprocess.run(["tasklist", "/FI", "IMAGENAME eq GovClaimStudio.exe"],
                            capture_output=True, text=True, timeout=30)
        assert "GovClaimStudio.exe" not in tl.stdout, tl.stdout
        # claims still on disk, still encrypted
        assert cghs_file.is_file() and rw_file.is_file()
        assert "__gcs_enc" in cghs_file.read_text(encoding="utf-8")
        # PID file cleaned up (STOP bat deletes it; app deletes on graceful exit)
        pid_file = USER_DIR / "govclaim.pid"
        assert not pid_file.exists(), "PID file left behind after STOP"

        print("[E2E] all 17 Windows checks passed against the packaged EXE")
    finally:
        _cleanup()
