# PHASE 10 REPORT — Windows x64 Portable EXE: Build, Verification & Release

**Repository:** `v8byvishal/GovClaim-Studio` (public)
**Branch:** `arena/188bdcde-govclaim-studio`
**Report date:** 2026-12-14 (UTC)
**Verified Windows run:** GitHub Actions `windows-latest`, run `49321342373`, conclusion **success**, commit `d991d522a888c343e7a463106827fdbf89274949`

---

## 1. Executive summary — mandate coverage

Phase 10 required a working Windows x64 portable EXE package for a hospital
PC with **no Python, Node, Docker, Git or admin rights**, built natively on
Windows, with **mandatory DPAPI verification on actual Windows**, a
**13-check packaged-EXE end-to-end run**, and an honest separation between
Windows-native and Linux-only results.

| Mandate | Status | Evidence |
| --- | --- | --- |
| Native Windows build (PyInstaller, Python 3.13 x64) | ✅ | CI run 49321342373, build step green |
| Portable package layout (exe + runtime + 2 bats + README) | ✅ | ZIP 653 entries, layout asserted by E2E |
| `START`/`STOP` bats: no PowerShell, no admin, no killing unrelated processes | ✅ | content-checked + executed on Windows |
| Server binds 127.0.0.1 only, shows startup/error messages, opens browser | ✅ | E2E checks 1–3 |
| Data under `%LOCALAPPDATA%\GovClaimStudio\`, outside package | ✅ | E2E check 10 + DPAPI tests |
| **DPAPI verification on actual Windows** (first-launch key, CurrentUser protect, save→restart→reopen both schemes, wrong-key/tampered rejection, no plaintext key beside claims) | ✅ **6/6 passed on Windows** | `packaging/windows/tests/test_dpapi_windows.py` |
| 13 packaged-EXE E2E checks | ✅ **13/13 passed on Windows** | `packaging/windows/tests/test_exe_e2e.py` |
| Full test suite re-run after Phase 10 code changes | ✅ Linux 246+2 skipped; Windows 197+49 skipped | §8, §9 |
| Release ZIP with exact size, SHA-256, build info | ✅ | §2, §7 |
| Excluded content (patient PDFs, private fixtures, claims, keys, `.git`/`.venv`/caches) | ✅ | ZIP forbidden-content scan in E2E step 0 |
| No rate unlocking / no invented inputs / limitations preserved | ✅ | §10 |
| Linux builds never presented as verified Windows executables | ✅ | §9 separation statement |

---

## 2. Deliverable A — the portable ZIP (exact facts)

**Where:** GitHub Release tag **`phase10-windows-portable`**
(`https://github.com/v8byvishal/GovClaim-Studio/releases/tag/phase10-windows-portable`),
asset `GovClaim-Studio-Windows-Portable.zip`, attached by the workflow's
release step after a fully green run (published 2026-12-14T15:26:50Z),
together with `BUILD_INFO.txt`. The same ZIP is also the run's Actions
artifact. (Direct download from this sandbox is not possible — artifact
hosts are blocked — so the workflow itself performs the upload.)

| Fact | Value |
| --- | --- |
| File name | `GovClaim-Studio-Windows-Portable.zip` |
| **Exact size** | **38,059,838 bytes** (≈36.3 MiB) |
| **SHA-256** | **`beb372ef072e61bb8af02b7eb80e8fd18168b3dd9af1573bc6100eaf18232f3f`** |
| ZIP entries | 653 |
| Built (UTC) | 2026-12-14 15:26:23Z |
| Source commit | `d991d522a888c343e7a463106827fdbf89274949` |
| Python | 3.13.17 (64-bit, AMD64) |
| PyInstaller | 6.22.3 (constraint `pyinstaller>=6.11,<7`) |
| Mode | onedir, console |
| Bind address | 127.0.0.1 only |
| User data | `%LOCALAPPDATA%\GovClaimStudio` |
| Encryption | AES-256-GCM, key wrapped by Windows DPAPI (CurrentUser) |

The same facts are committed to the repository as
`BUILD_INFO_WINDOWS.txt` (written by the CI run itself, commit
`3be930e`, message ends with `[skip ci]` so verification does not re-run).

**Excluded from the ZIP (verified programmatically in E2E step 0):**
patient PDFs, generated claim PDFs, private test fixtures
(`tests/private`), claim records, keys, runtime data, `.git`, `.venv`,
caches, temp logs, any `.pdf`, any `claim_key*`, any `claims/` tree.

---

## 3. Deliverable B — packaging spec & reproducible build instructions

Shipped **separately from the binary** as repository files:

| File | Purpose |
| --- | --- |
| `packaging/windows/WINDOWS_BUILD_SPEC.md` | Full build specification: target, package layout, build steps, bundled-resource rationale, path redirection table, startup/shutdown contract, verification plan, non-goals |
| `packaging/windows/build_windows.bat` | Idempotent one-command build (no admin, no PowerShell): Python ≥3.13 x64 check → venv (or `PYTHON=` override) → deps → PyInstaller → assemble → ZIP + SHA-256 |
| `packaging/windows/GovClaimStudio.spec` | PyInstaller onedir spec with explicit datas, `collect_all` for pdfminer/pypdfium2/fpdf/PIL/cryptography/charset_normalizer, and all 13 `app.*` modules as hiddenimports (function-level imports made explicit) |
| `packaging/windows/entry.py` | Trivial entry → `app.server.main()` |
| `packaging/windows/assemble.py` | Stages package tree, forbidden-content scan, ZIP, SHA-256, `BUILD_INFO.txt` |
| `packaging/windows/requirements-build.txt` | `pyinstaller>=6.11,<7`, `pytest>=8` (no nested `-r`; pip resolves those relative to the file's directory) |
| `.github/workflows/windows-build.yml` | Reproducible CI pipeline (below) |

**To rebuild on any Windows 10/11 x64 machine:** install Python 3.13 x64,
clone the repo, run `packaging\windows\build_windows.bat` from Command
Prompt. Result: `dist\GovClaim-Studio-Windows-Portable.zip` +
`dist\BUILD_INFO.txt`.

**CI pipeline (workflow `Windows Portable Build`, id 453713929):**
checkout → setup-python 3.13 x64 (pip cache) → venv + deps →
**full test suite** → **DPAPI module test** → **build bat + assemble** →
**packaged-EXE E2E** → step outputs surfaced as API-readable annotations
+ job summary → ZIP artifact upload → commit `BUILD_INFO_WINDOWS.txt`
(`[skip ci]`) → **GitHub Release attach** (when `release.flag` exists or
`create_release` dispatch input is set). Triggers: `push` to `arena/**`
and `workflow_dispatch`. *Why push-triggered:* the sandbox GitHub App
token cannot call the workflow-dispatch API (403, `actions:write`), and
GitHub only registers workflows present on the default branch — PR #2
merged the workflow to `main` for registration; runs execute the pushed
ref's own workflow file.

---

## 4. Deliverable C — actual Windows build + runtime test results

All results below are **Windows-native** (real `windows-latest` runner,
real packaged EXE started via the shipped START bat). Run
`49321342373` — **conclusion: success**, every step green.

### 4.1 Test suite gate (run on Windows)

```
197 passed, 49 skipped in 25.87s   (Python 3.13.17, win32)
```

* The 49 skips are the `tests/private/` cases whose five patient bill
  PDFs and the workspace-only `PROJECT_INPUT_AUDIT.md` are **never
  distributed** (gitignored). They skip cleanly — **never counted as
  passes**. All distributable tests passed on Windows.
* Local Linux count reconciles: 246 = 197 passed + 49 skipped.

### 4.2 Mandatory DPAPI verification — 6/6 PASSED (actual Windows)

`packaging/windows/tests/test_dpapi_windows.py` (module redirects
`LOCALAPPDATA` to a temp sandbox **before** importing `app.*`, so the
real `%LOCALAPPDATA%\GovClaimStudio` layout is exercised hermetically):

| # | Check | Result |
| --- | --- | --- |
| 1 | First-launch key creation; key at `%LOCALAPPDATA%\GovClaimStudio\claim_key.bin`; file on disk ≠ key; raw `CryptUnprotectData` (flag 0x1) recovers the exact 32-byte key; stable across calls and module reload | ✅ PASSED |
| 2 | Synthetic CGHS claim: save → encrypted `__gcs_enc`/`A256GCM` envelope, no plaintext → module reload (restart) → fresh store → reopen → decrypt → patient/bill intact; independent envelope decrypt | ✅ PASSED |
| 3 | Synthetic Railway claim: save → reopen → decrypt intact | ✅ PASSED |
| 4 | Wrong-key rejection: patched 32-byte key → `ClaimCipherError` on load (never a silent wrong read) | ✅ PASSED |
| 5 | Tampered record rejection: one base64 ciphertext character flipped → `ClaimCipherError`; restore → readable again | ✅ PASSED |
| 6 | No plaintext key beside claims: key outside claims dir; every claim file an envelope with zero key bytes and zero plaintext; no key-named files in claims tree | ✅ PASSED |

Production encryption was used exactly as shipped — **nothing weakened
for testing**; synthetic data only.

### 4.3 Packaged-EXE end-to-end — 13/13 PASSED (actual Windows)

`packaging/windows/tests/test_exe_e2e.py` — the real ZIP layout, START
bat → exe → STOP bat, HTTP against `127.0.0.1:8765`:

| # | Check | Result |
| --- | --- | --- |
| 1 | Packaged app starts via `START_GOVCLAIM_STUDIO.bat`; console shows startup banner | ✅ |
| 2 | Localhost-only bind: `netstat` shows `127.0.0.1:8765 LISTENING`, never `0.0.0.0`/`[::]` | ✅ |
| 3 | Startup shows browser URL `http://127.0.0.1:8765/`; auto-open attempted with **no failure message** on the runner (see honesty note §9) | ✅ |
| 4 | Root HTML served with **both screens**: `id="page-cghs"`, `id="page-railway"`, Railway fields present; `/api/health` ok | ✅ |
| 5 | **Synthetic PDF upload + extraction** on the EXE: Railway synthetic fixture → patient name, bill number, item count 3 recovered | ✅ |
| 6 | CGHS scheme **save** (201, claim id) | ✅ |
| 7 | Railway scheme **save** (201, claim id) | ✅ |
| 8 | **Restart** (STOP bat → START bat): CGHS claim reopens, decrypted, patient intact | ✅ |
| 9 | Second restart: Railway claim reopens intact | ✅ |
| 10 | **Encrypted storage + DPAPI key**: claim files under `%LOCALAPPDATA%\GovClaimStudio\claims\…` are `__gcs_enc` envelopes with no plaintext; key file outside claims, DPAPI-wrapped (not 32 raw bytes); package tree contains no key, no claims, no `.enc`; release ZIP scan (step 0) found no PDFs/keys/claims/.git/.venv/tests | ✅ |
| 11 | **Draft PDF**: CGHS preview has `DRAFT — PORTAL FORMAT NOT VERIFIED` banner, `Annexure 1 — IP Pharmacy` page and the `SYNTHETIC EXE ITEM` line; Railway preview has `DRAFT — RAILWAY FORMAT NOT VERIFIED` | ✅ |
| 12 | **Tampered record rejected** (HTTP ≥400 with error) then restored → 200 again | ✅ |
| 13 | **Safe shutdown**: STOP bat stops only GovClaim Studio, process gone from `tasklist`, port free, PID file removed, claims still on disk and still encrypted (**no data loss at rest**) | ✅ |

Script-content guard: both bats are verified to contain **no
`powershell`/`pwsh`/`ExecutionPolicy` in executable lines** (comments may
state they are *not* used) and no `python.exe` invocation.

---

## 5. Frozen-path & asset handling (code changes in Phase 10)

| Concern | Development (unchanged, byte-identical) | Frozen build |
| --- | --- | --- |
| Claims | `<repo>/data/claims` | `%LOCALAPPDATA%\GovClaimStudio\claims` |
| Railway catalogue (user-imported) | `<repo>/data/catalogue/railway_rates.json` | `%LOCALAPPDATA%\GovClaimStudio\catalogue\` |
| DPAPI key | `%LOCALAPPDATA%\GovClaimStudio\claim_key.bin` (moved from `%APPDATA%` per mandate) | same |
| PID file (for STOP bat) | n/a | `%LOCALAPPDATA%\GovClaimStudio\govclaim.pid` (written only when `sys.frozen`) |
| CGHS catalogue (read-only) | `<repo>/data/catalogue/cghs_rates.json` | bundled copy under `_MEIPASS/data/catalogue` |
| Static UI | `<repo>/app/static` | bundled `_MEIPASS/app/static` |
| PDF fonts | `<repo>/data/fonts` (new; DejaVu Sans/Bold/Mono + license committed) | bundled `_MEIPASS/data/fonts` — replaces the old hardcoded `/usr/share/fonts/truetype/dejavu` |

All redirection lives in the new `app/paths.py`
(`is_frozen`, `resource_root`, `user_data_dir`, `claims_dir`,
`railway_catalogue_file`, `pid_file_path`). Browser auto-open and PID-file
writing activate only when frozen; `GOVCLAIM_NO_BROWSER=1` disables the
browser (CI never needed it — the runner reported no open failure).
Dynamic imports (pdfgen, extraction, portal, rates, duplicates,
railway_rates — all function-level) are covered by analysis **and** an
explicit hiddenimports list.

---

## 6. Startup / shutdown / packaging contract (as shipped)

* **START bat** — flat, `goto`-based (no nested cmd blocks): verifies
  `GovClaimStudio\GovClaimStudio.exe` exists (friendly error + pause if
  not), prints the URL, runs the exe **foreground** in its own folder;
  pauses with the error text only on non-zero exit; closing the window
  stops the app. No PowerShell, no ExecutionPolicy, no hidden windows,
  no admin.
* **Console messages** — success banner (URL, catalogue status); on port
  conflict: *"port already in use — GovClaim Studio may already be
  running. Stop it with STOP_GOVCLAIM_STUDIO.bat…"* and exit code 1;
  other bind failures print the OS error. Exit code 0 on clean stop.
* **STOP bat** — flat `goto` structure: reads the PID file, verifies the
  PID's image name **is** `GovClaimStudio.exe`, then
  `taskkill /PID … /T /F`; fallback `taskkill /IM GovClaimStudio.exe
  /T /F`. **Never** touches `python.exe` or unrelated processes; no
  admin; no PowerShell; deletes the PID file; reports *"has been
  stopped"* or *"does not appear to be running"*.
* **Package layout** — `GovClaimStudio/GovClaimStudio.exe` +
  `GovClaimStudio/_internal/…` + `START_GOVCLAIM_STUDIO.bat` +
  `STOP_GOVCLAIM_STUDIO.bat` + `README_WINDOWS_ENGLISH.md` (plain-English
  hospital-user guide: start/stop, data location, security facts,
  limitations, troubleshooting) + `BUILD_INFO.txt`.

---

## 7. Build & release facts (exact)

```
zip_name        : GovClaim-Studio-Windows-Portable.zip
zip_size_bytes  : 38059838
zip_sha256      : beb372ef072e61bb8af02b7eb80e8fd18168b3dd9af1573bc6100eaf18232f3f
zip_entries     : 653
built_utc       : 2026-12-14 15:26:23Z
git_commit      : d991d522a888c343e7a463106827fdbf89274949
python          : 3.13.17 (AMD64)
pyinstaller     : 6.22.3
mode            : onedir (console)
target_platform : Windows 10/11 x64
bind_address    : 127.0.0.1 only
user_data       : %LOCALAPPDATA%\GovClaimStudio
encryption      : AES-256-GCM key wrapped by Windows DPAPI (CurrentUser)
```

Release: tag `phase10-windows-portable`, assets
`GovClaim-Studio-Windows-Portable.zip` (38,059,838 B) and
`BUILD_INFO.txt` (699 B), attached by the green run itself. Source of
truth in-repo: `BUILD_INFO_WINDOWS.txt`.

---

## 8. Linux-only results (kept strictly separate)

| Gate | Result |
| --- | --- |
| Focused subset after Phase 10 code changes (startup, models, extract API, preservation, claim PDF) | **33 passed / 0 failed** (14.9 s) |
| **Single mandated full suite** after Phase 10 changes (`tests` + `packaging/windows/tests`) | **246 passed, 0 failed, 2 skipped** (541.37 s) — the 2 skips are the Windows-only test modules, which skip on Linux by design |
| Local re-run of private preservation module after skip fix | 3 passed |

The Windows-only modules (`test_dpapi_windows.py`, `test_exe_e2e.py`)
skip on Linux (`allow_module_level` platform guard) — they are never
counted as passes outside Windows.

---

## 9. Honesty statement — what is Windows-verified and what is not

**Windows-verified (actually executed on `windows-latest` against the
packaged EXE):** the full distributable suite (197 passed), all 6 DPAPI
checks, the PyInstaller build + assembly + ZIP + SHA-256, and all 13
packaged-EXE E2E checks — runs `49319649660` and `49321342373`
(conclusions: success).

**Not verifiable headless (stated plainly):**
* **Browser GUI open** — the runner has no visible desktop. Check 3
  proves the URL message is shown and `webbrowser.open` returned success
  (no failure line); an actual browser window appearing on a hospital
  monitor is not something a headless CI can observe.
* **Visual PDF appearance** — text content (banners, annexures, item
  rows) is asserted via pdfplumber; pixel-level rendering is not.
* **CGHS bill *PDF* upload on Windows** — the repository contains no
  distributable CGHS-format synthetic bill builder (the five real CGHS
  bills are private and excluded by mandate). On Windows, CGHS upload
  capability is covered by the suite's extract-endpoint tests; the
  packaged-EXE upload+extract flow is exercised end-to-end with the
  Railway synthetic fixture, and CGHS save/reopen/PDF is exercised with
  a deterministic extraction snapshot. No claim is made beyond this.
* **This sandbox is Linux** — no Linux-produced file is presented as a
  verified Windows executable; every Windows claim above comes from the
  named GitHub Actions run.

**Iteration log (all on the real Windows runner — failures fixed, never
worked around):** run history from first trigger to green:
`49312656826` nested `-r` in build requirements →
`49313100553` pytest absent from CI tooling →
`49313511293`/`49314783882`/`49315735894` private test asserted the
gitignored audit document (now skips, never counted as pass) →
`49316196722` `pytest.raises` caught a stale exception class after
module reload →
`49317487802` E2E flagged the *word* "PowerShell" inside comments →
`49318767941` STOP bat cmd parse error (nested-block echo) →
`49319649660` **first full green** →
`49321336899` sibling-run race on the facts-commit push (two pushes I
issued in parallel) →
`49321342373` **full green incl. release + facts commit**.
Raw step outputs remain readable via the run's API annotations/job
summary; raw log download hosts are blocked from this sandbox.

---

## 10. Preserved limitations, exclusions & blockers (unchanged by packaging)

Packaging changed **paths and distribution only**. No rate was unlocked,
invented, or calculated:

1. **Semi-Private base-rate column remains unconfirmed** —
   `base_rate_column = null`, production rate calculation stays disabled,
   `ward_calculated = 0` (Phase 5 pins still green).
2. **Production CGHS rate calculations remain disabled** — raw printed
   rates only; no Non-NABH/NABH/Super-Speciality column is assumed.
3. **Railway rate catalogue pending** — no Railway rate list was ever
   supplied; imports stay user-driven and isolated under
   `%LOCALAPPDATA%` when frozen.
4. **Both portal mappings pending** — CGHS portal parse awaits a portal
   sample (`awaiting_sample`); Railway portal mappings likewise; the
   CGHS parser never runs on Railway text.
5. **All PDFs are drafts** — banners `DRAFT — PORTAL FORMAT NOT
   VERIFIED` / `DRAFT — RAILWAY FORMAT NOT VERIFIED` and the footer
   "not an official government form" remain; **never submit generated
   PDFs as official claim forms**.
6. **Private inputs stay out of the release** — five patient bills,
   `PROJECT_INPUT_AUDIT.md`, private manifests, and all claim/key/runtime
   data are excluded from the ZIP (asserted in E2E step 0).
7. **Blockers unchanged:** base-rate column decision (user), Railway
   catalogue, Railway portal sample, CGHS portal-paste sample, final
   official PDF template, Railway bill PDFs.

**Stop point:** Phase 10 is complete — release `phase10-windows-portable`
published with the verified ZIP, this report committed. No unrelated
features or redesign were undertaken.
