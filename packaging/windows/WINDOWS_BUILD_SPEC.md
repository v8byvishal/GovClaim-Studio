# GovClaim Studio — Windows Portable Build Specification (Phase 10)

This document is the **reproducible build recipe** for
`GovClaim-Studio-Windows-Portable.zip`. It is shipped as documentation,
separate from the binary package itself.

## 1. Target

| Item | Value |
| --- | --- |
| Artifact | `GovClaim-Studio-Windows-Portable.zip` |
| Platform | Windows 10/11 **x64** |
| Python | **3.13 x64** (exact CI version: see workflow) |
| Packager | **PyInstaller ≥ 6.11, < 7** (onedir, console) |
| Entry point | `packaging/windows/entry.py` → `app.server.main()` |
| Bind address | `127.0.0.1` only (`DEFAULT_HOST`, `GOVCLAIM_HOST` is unused by design) |
| User data | `%LOCALAPPDATA%\GovClaimStudio\` (claims, DPAPI key, catalogue, PID) |
| Admin rights | Not required |

## 2. Package layout (exactly what ships)

```
GovClaim-Studio-Windows-Portable.zip
├── GovClaimStudio/
│   ├── GovClaimStudio.exe        ← console app
│   └── _internal/                ← Python runtime, dependencies,
│                                    app/static, data/fonts,
│                                    data/catalogue/cghs_rates.json
├── START_GOVCLAIM_STUDIO.bat
├── STOP_GOVCLAIM_STUDIO.bat
├── README_WINDOWS_ENGLISH.md
└── BUILD_INFO.txt                ← build time, git sha, python/pyinstaller
                                    versions, zip size + SHA-256
```

**Never included:** patient PDFs, generated claim PDFs, private test
fixtures, claim records, encryption keys, runtime data, `.git`, `.venv`,
caches, temporary logs.

## 3. Reproducible build steps (Windows 10/11 x64)

1. Install **Python 3.13 x64** from python.org (no admin needed for a
   user-level install; add to PATH).
2. Clone or copy the repository:
   `git clone https://github.com/v8byvishal/GovClaim-Studio.git`
3. Open **Command Prompt** (no PowerShell required) and run:

   ```bat
   cd GovClaim-Studio
   packaging\windows\build_windows.bat
   ```

   The script (idempotent, safe to re-run):
   - verifies 64-bit Python ≥ 3.13,
   - creates `.venv`, installs `requirements.txt` +
     `packaging/windows/requirements-build.txt`,
   - cleans `build/` and `dist/GovClaimStudio/`,
   - runs `pyinstaller --noconfirm --clean packaging/windows/GovClaimStudio.spec`,
   - runs `python packaging/windows/assemble.py` (stages bats + README +
     BUILD_INFO, copies the onedir tree, zips, computes SHA-256).

4. Result: `dist\GovClaim-Studio-Windows-Portable.zip` plus
   `dist\BUILD_INFO.txt` with size and SHA-256.

## 4. What the spec bundles (and why)

| Bundle | Reason |
| --- | --- |
| `app/static` → `app/static` | UI served by `app/server.py` (`STATIC_DIR`) — resolved via `app/paths.py:resource_root()` when frozen. |
| `data/fonts` → `data/fonts` | DejaVu Sans / Bold / Mono (+ license) for `app/pdfgen.py` (₹ glyph); replaces the hardcoded Linux font path. |
| `data/catalogue/cghs_rates.json` | Read-only CGHS catalogue (1,998 records) resolved via `ROOT` = `_MEIPASS` when frozen. |
| `collect_all` for `pdfminer`, `pypdfium2`, `fpdf`, `PIL`, `cryptography`, `charset_normalizer` | Data files and native libraries that static analysis misses (pdfminer operator maps, pypdfium2 `.dll`, fpdf fonts, PIL plugins, OpenSSL binaries). |
| `tkinter` excluded | Unused; avoids shipping an extra GUI runtime. |

Dynamic-import handling: the app imports PDF backends lazily inside
functions (`pdfplumber`, `pypdfium2`, `fpdf`, `cryptography.hazmat...`).
`collect_all` + hiddenimports cover these; `pdfplumber` itself is
installed and collected as a normal package.

## 5. What is deliberately redirected when frozen

| Resource | Development (unchanged) | Frozen build |
| --- | --- | --- |
| Claims | `<repo>/data/claims` | `%LOCALAPPDATA%\GovClaimStudio\claims` |
| Railway catalogue | `<repo>/data/catalogue/railway_rates.json` | `%LOCALAPPDATA%\GovClaimStudio\catalogue\railway_rates.json` |
| DPAPI key | `%LOCALAPPDATA%\GovClaimStudio\claim_key.bin` (was `%APPDATA%`) | same (Phase 10 location) |
| PID file | n/a | `%LOCALAPPDATA%\GovClaimStudio\govclaim.pid` |
| Hospital-format profiles (Phase 9.6) | `<repo>/data/hospital_profiles.json` | `%LOCALAPPDATA%\GovClaimStudio\hospital_profiles.json` |
| Extraction config (Phase 9.6, optional) | `<repo>/data/extraction_config.json` | `%LOCALAPPDATA%\GovClaimStudio\extraction_config.json` |
| Browser open / PID write | n/a | only when `sys.frozen`; disabled by `GOVCLAIM_NO_BROWSER=1` |

All redirection is in `app/paths.py`; development behaviour and the test
suite remain byte-identical to Phase 9.

## 6. Startup / shutdown contract

- Console messages: success banner + browser hint; on failure a clear
  error (port in use → run STOP bat first; other OSError → message) and
  exit code 1.
- `START_GOVCLAIM_STUDIO.bat`: `cd` to its own folder, foreground run,
  pauses only on non-zero exit. No PowerShell, no ExecutionPolicy, no
  hidden windows, no admin.
- `STOP_GOVCLAIM_STUDIO.bat`: reads the PID file, verifies the PID's
  image name is `GovClaimStudio.exe`, then `taskkill /PID … /T /F`;
  fallback `taskkill /IM GovClaimStudio.exe /T /F`. **Never** kills
  `python.exe` or any unrelated process.

## 7. Verification (Windows-native, run by CI)

1. **Linux/CI gate:** full pytest suite (`tests/`, `tests/private/` skips
   cleanly when the five private bill PDFs are absent).
2. **DPAPI test on Windows** (`packaging/windows/tests/test_dpapi_windows.py`):
   first-launch key creation, `CurrentUser` DPAPI protection, synthetic
   CGHS save → restart → reopen decrypt, Railway save → reopen, wrong-key
   and tampered-record rejection, key/claims separation under
   `%LOCALAPPDATA%`, no plaintext key beside claims.
3. **Build:** PyInstaller onedir → assemble → zip + SHA-256 + size.
4. **EXE end-to-end** (`packaging/windows/tests/test_exe_e2e.py`) — the
   17 checks: process start; localhost-only bind (`127.0.0.1:8765`
   LISTENING, never `0.0.0.0`); browser-open message; `/` and `/cghs`
   render; `/railway` renders; synthetic CGHS upload + extract; scheme A
   save → restart → reopen; scheme B save → restart → reopen; encrypted
   file on disk + DPAPI key outside the claims dir; draft PDF has banner
   + annexures; STOP bat shuts down safely; claims survive restart; no
   forbidden content in the package; **Phase 9.5/9.6 surfaces on the
   bundle** (admin status with no default PIN, letterhead settings,
   rate overrides, local rates, Railway custom codes); **Standard
   Government Bill JSON + PDF**; **patient correction + undo with the
   extraction snapshot intact**; **format profile propose → approve →
   list with the store under `%LOCALAPPDATA%`**.

Results of these runs are recorded in `PHASE_10_REPORT.md`. Windows-native
results are always separated from Linux-only results.

## 8. Versioning

`BUILD_INFO.txt` (inside the zip and in `dist/`) records: UTC build time,
git commit SHA, Python version, PyInstaller version, mode, bind address,
user-data location, encryption summary, zip size and SHA-256.

## 9. Explicit non-goals

- No rate unlocking, no invented rates, no base-rate column — the
  packaging step changes **paths and distribution only**.
- No Linux-produced file is ever presented as a verified Windows
  executable; verification happens only on a real Windows runner via the
  packaged EXE.
