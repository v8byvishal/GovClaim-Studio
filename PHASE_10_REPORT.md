# Phase 10 — Windows x64 Portable Startup Repair & Verified Release

> **SUPERSEDED — SECURITY BLOCKER:** the onefile launcher documented below
> triggered SentinelOne `"Detected suspicious file"` / `"Suspicious file executed"`
> on the user's endpoint. This report describes *runtime* verification only,
> not security acceptance. See `SECURITY_INVESTIGATION_REPORT.md` for the
> exact detection findings, corrected onedir build (`51593685089`), signing
> limitation and UNVERIFIED SentinelOne status. **Do not deploy the onefile
> build described in this historical report.**

All Windows claims in this report come from the **actual Windows runner**
(`windows-latest`, Windows x64, Python 3.13.17, PyInstaller 6.22.3) in
GitHub Actions workflow `Windows Portable Build` — not from a Linux build.

## Final verified run

| Field | Value |
| --- | --- |
| Workflow run | `51589143355` (success, all steps green) |
| Commit | `243f7c7` on `arena/b91d62fe-govclaim-studio` (only `PHASE_10_REPORT.md` was updated afterwards; no packaged input changed except the `git_commit` line in `BUILD_INFO.txt`) |
| Artifact | `GovClaim-Studio-Windows-Portable` (Actions artifact on the run) |
| Portable ZIP size | `48,929,378` bytes |
| Portable ZIP SHA-256 | `221a4096b3f879c0f3f5481c25e3e355429b8d163fa6af089d085dcd3a85b72e` |
| ZIP entries | `691`, CRC verified (`zipfile.testzip() is None`) |
| Annotations | 26 notices, 1 runner Node deprecation warning, **0 failures** |

Download the ZIP from the run's artifact:
`https://github.com/v8byvishal/GovClaim-Studio/actions/runs/51589143355`
→ **Artifacts → GovClaim-Studio-Windows-Portable**.
No GitHub Release was published.

## Mandatory Windows verification (13 packaged-EXE checks)

Executed by `packaging/windows/tests/test_exe_e2e.py` against the **final
extracted portable ZIP** with a fresh sandboxed `%LOCALAPPDATA%` and no
pre-existing user data:

1. `GovClaim Studio.exe` one-click launcher starts the bundled backend
   `GovClaimStudio\GovClaimStudio.exe` with `CREATE_NO_WINDOW`; readiness is
   confirmed via `/api/health` and diagnostic logs in
   `%LOCALAPPDATA%\GovClaimStudio\logs`.
2. Server binds `127.0.0.1:8765` only (never `0.0.0.0` or `[::]`).
3. Default browser auto-open is requested by the launcher (verified in
   `launcher.log`; GUI window visibility itself is not observable on a
   headless runner and is not claimed as observed).
4. Root HTML serves both CGHS and Railway scheme screens, the Exit control,
   and local PDF.js + worker (`/static/vendor/pdfjs/...`).
5. Synthetic Railway PDF upload + extraction succeeds inside the EXE.
6. CGHS claim save succeeds with Owner login + CSRF.
7. Railway claim save succeeds with Owner login + CSRF.
8. `CN003 × 2` returns `700.00 × 2 = 1,400.00` for General, Semi Private and
   Private ward master columns (`rate_general`, `rate_semi_private`,
   `rate_private`).
9. Stop via shipped `STOP_GOVCLAIM_STUDIO.bat`, restart, and encrypted CGHS
   claim reopens decrypted.
10. Second restart and encrypted Railway claim reopens decrypted.
11. Claim files and DPAPI-protected `claim_key.bin` exist only under
    `%LOCALAPPDATA%\GovClaimStudio`, encrypted with `__gcs_enc` / `A256GCM`;
    no claims, keys or patient PDFs are inside the package.
12. Draft PDF preview contains the DRAFT banner, `Annexure 1 — IP Pharmacy`
    and synthetic annexure line item; Railway preview contains its DRAFT
    banner.
13. Tampered encrypted record is rejected and restores cleanly; in-app
    authenticated `Exit GovClaim Studio` (`/api/app/exit`) stops the backend,
    releases port 8765, exits both EXEs, cleans up `govclaim.pid`, and leaves
    encrypted claims intact. Duplicate launcher launches are refused by the
    single-instance mutex without spawning a second backend.

Additional gates on the same run:
- Full distributable pytest suite on real Windows: only the 3 documented
  absent-input preservation failures; all other tests pass.
- `packaging/windows/tests/test_dpapi_windows.py`: all actual-Windows DPAPI
  checks pass (0 failures).
- ZIP integrity, bundled resources (`app/static`, `data/fonts`,
  `data/catalogue/cghs_rates.json`, `app.py`,
  `reference/original_legacy_app.zip`) and PowerShell-free batch scripts
  verified.

## Confirmed startup causes repaired

- `packaging/windows/requirements-build.txt` nested `-r` include broke venv
  setup from a fresh checkout.
- `app/entry_guard.py` used `Path(__file__)` in frozen `_internal/app` and
  could not find the verified entrypoint boundary; now uses
  `app.paths.resource_root()`.
- `.gitignore` excluded `reference/original_legacy_app.zip`; force-tracked so
  the preserved archive ships and passes its SHA check.
- `tools/import_cghs_catalogue.py` rewrote `cghs_rates.json` with CRLF on
  Windows, breaking the hash-pinned catalogue; now writes deterministic
  UTF-8/LF bytes.
- PyInstaller 6.22 `COLLECT()` requires EXE instances as positional
  arguments; the launcher is built as a standalone one-file EXE so the root
  `GovClaim Studio.exe` needs no sibling `_internal`.
- Launcher Win32 API errors: `CreateMutexW`, `ReleaseMutex`, `CloseHandle` and
  `GetModuleHandleW` are in `kernel32.dll` (not `user32.dll`);
  `ctypes.wintypes.LRESULT` is absent on Python 3.13 (use `ctypes.c_ssize_t`);
  explicit 64-bit argtypes/restypes prevent HWND truncation.
- `STOP_GOVCLAIM_STUDIO.bat` had an unescaped parenthesis inside a cmd `if`
  block and a blocking `pause`; both fixed.
- Server TCP RST (WinError 10053) on early 401/403/409 responses with unread
  POST bodies: bounded `_drain_request_body()` now runs before early auth,
  CSRF and Railway pending-catalogue error responses.
- Duplicate launcher now focuses/reopens the running app instead of showing a
  blocking modal dialog.
- Launcher sets `GOVCLAIM_NO_BROWSER=1` for its backend child so only one
  browser tab is opened.

## UX and security preserved

Double-click `GovClaim Studio.exe` → single-instance mutex → backend starts
with no console → readiness polling → default browser opens → small status
window with **Exit GovClaim Studio** button; in-app **Exit GovClaim Studio**
requires Owner unlock + CSRF and gracefully shuts down only this backend.
Logs live in `%LOCALAPPDATA%\GovClaimStudio\logs`. No Python, Node, Docker,
PowerShell, CMD, admin rights or manual URL entry is needed to run the app.
Owner authentication, CSRF, AES-256-GCM + Windows DPAPI encryption, scheme
separation, loopback-only binding and audit history remain intact.

## Honest limitations

- Headless GitHub runners cannot visually confirm window rendering or the
  user's default browser window; launcher log confirms the browser open
  request and the packaged status window is created by Win32 calls.
- Windows SmartScreen may warn on this unsigned build; the portable README
  explains the choice honestly.
- No GitHub Release was created and no Drive upload of the Windows ZIP was
  performed (the sandbox cannot fetch GitHub Actions blob storage bytes).

*Claims produced by the application remain drafts requiring human verification.*
