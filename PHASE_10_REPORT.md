# PHASE 10 REPORT — Windows x64 Portable EXE: Build, Verification & Release

**Repository:** `v8byvishal/GovClaim-Studio` (public)
**Branch:** `arena/fc407af1-govclaim-studio`
**Report date:** 2026-12-15 (UTC)
**Verified Windows run:** GitHub Actions `windows-latest`, run `49528832141`,
conclusion **success**, commit `01a12f3de797842cc4e469ef09e9030bc9ba7120`
(first full green: run `49528181078` on `d27c60a`; final report-tree green:
run `49530001286` on `b56a9c4`)

---

## 1. Executive summary — mandate coverage

Phase 10 required a working Windows x64 portable EXE package for a hospital
PC with **no Python, Node, Docker, Git or admin rights**, built natively on
Windows, with **mandatory DPAPI verification on actual Windows**, a
**packaged-EXE end-to-end run (17 checks: the original 13 plus 4 covering
the Phase 9.5/9.6 surfaces)**, and an honest separation between
Windows-native and Linux-only results.

| Mandate | Status | Evidence |
| --- | --- | --- |
| Native Windows build (PyInstaller, Python 3.13 x64) | ✅ | CI run 49528832141, build step green |
| Portable package layout (exe + runtime + 2 bats + README) | ✅ | ZIP 653 entries, layout asserted by E2E |
| `START`/`STOP` bats: no PowerShell, no admin, no killing unrelated processes | ✅ | content-checked + executed on Windows |
| Server binds 127.0.0.1 only, shows startup/error messages, opens browser | ✅ | E2E checks 1–3 |
| Data under `%LOCALAPPDATA%\GovClaimStudio\`, outside package | ✅ | E2E check 10 + DPAPI tests |
| **DPAPI verification on actual Windows** (first-launch key, CurrentUser protect, save→restart→reopen both schemes, wrong-key/tampered rejection, no plaintext key beside claims) | ✅ **6/6 passed on Windows** | `packaging/windows/tests/test_dpapi_windows.py` |
| 17 packaged-EXE E2E checks (13 original + 4 for Phase 9.5/9.6) | ✅ **17/17 passed on Windows** | `packaging/windows/tests/test_exe_e2e.py` |
| Full test suite re-run after Phase 10 changes | ✅ Linux **300 passed / 49 skipped / 0 failed**; Windows **300 passed / 49 skipped / 0 failed** | §8, §4.1 |
| Release ZIP with exact size, SHA-256, build info | ✅ | §2, §7 (Actions artifact; facts in-repo) |
| Excluded content (patient PDFs, private fixtures, claims, keys, `.git`/`.venv`/caches) | ✅ | ZIP forbidden-content scan in E2E step 0 |
| No rate unlocking / no invented inputs / limitations preserved | ✅ | §10 |
| Linux builds never presented as verified Windows executables | ✅ | §9 separation statement |

---

## 2. Deliverable A — the portable ZIP (exact facts)

**Where:** GitHub Actions artifact `GovClaim-Studio-Windows-Portable` on
run `49528832141` (upload step green), plus the in-repo facts file
`BUILD_INFO_WINDOWS.txt` written by the run itself. *Direct download from
this sandbox is not possible — artifact/log hosts are blocked (EOF) — so
the workflow itself performs the upload; the artifact is downloadable
from the run page in a browser.*

**No GitHub Release was created in this Phase 10 pass.** The workflow's
release step is gated on the `create_release` dispatch input (default
false) and no `release.flag` was set; the sandbox token cannot call the
workflow-dispatch API (403). The earlier release
`phase10-windows-portable` belongs to the pre-9.5/9.6 tree and must not
be mistaken for this build. Attaching this ZIP as a release is a
publishing action and was deliberately left to an explicit user choice.

| Fact | Value |
| --- | --- |
| File name | `GovClaim-Studio-Windows-Portable.zip` |
| **Exact size** | **38,184,797 bytes** (≈36.4 MiB) |
| **SHA-256** | **`d68259061f8cb20dfa7f2f8ac09adb2da53e9690939f64f55abd19c6da20658e`** |
| ZIP entries | 653 |
| Built (UTC) | 2026-12-15 11:25:57Z |
| Source commit | `01a12f3de797842cc4e469ef09e9030bc9ba7120` |
| Python | 3.13.17 (64-bit, AMD64) |
| PyInstaller | 6.22.3 (constraint `pyinstaller>=6.11,<7`) |
| Mode | onedir, console |
| Bind address | 127.0.0.1 only |
| User data | `%LOCALAPPDATA%\GovClaimStudio` |
| Encryption | AES-256-GCM, key wrapped by Windows DPAPI (CurrentUser) |

The same facts are committed to the repository as
`BUILD_INFO_WINDOWS.txt` (written by the CI run itself, message ends
with `[skip ci]` so verification does not re-run). Every green run
rebuilds the ZIP (build timestamp is embedded), so its SHA differs per
run while each artifact is individually verified; the table above is
run `49528832141`'s artifact, and `BUILD_INFO_WINDOWS.txt` always
carries the latest green run's facts.

**Excluded from the ZIP (verified programmatically in E2E step 0):**
patient PDFs, generated claim PDFs, private test fixtures
(`tests/private`), claim records, keys, runtime data, `.git`, `.venv`,
caches, temp logs, any `.pdf`, any `claim_key*`, any `claims/` tree.

---

## 3. Deliverable B — packaging spec & reproducible build instructions

Shipped **separately from the binary** as repository files:

| File | Purpose |
| --- | --- |
| `packaging/windows/WINDOWS_BUILD_SPEC.md` | Full build specification: target, package layout, build steps, bundled-resource rationale, path redirection table (incl. Phase 9.6 `hospital_profiles.json` / `extraction_config.json` → `%LOCALAPPDATA%`), startup/shutdown contract, verification plan (17 checks), non-goals |
| `packaging/windows/build_windows.bat` | Idempotent one-command build (no admin, no PowerShell): Python ≥3.13 x64 check → venv (or `PYTHON=` override) → deps → PyInstaller → assemble → ZIP + SHA-256 |
| `packaging/windows/GovClaimStudio.spec` | PyInstaller onedir spec with explicit datas, `collect_all` for pdfminer/pypdfium2/fpdf/PIL/cryptography/charset_normalizer, and hiddenimports covering **all** `app.*` modules incl. Phase 9.5 (`admin`, `settings`, `local_rates`, `overrides`, `railway_workflow`) and Phase 9.6 (`standard_bill`, `extraction.*`) |
| `packaging/windows/entry.py` | Trivial entry → `app.server.main()` |
| `packaging/windows/assemble.py` | Stages package tree, forbidden-content scan, ZIP, SHA-256, `BUILD_INFO.txt` |
| `packaging/windows/requirements-build.txt` | `pyinstaller>=6.11,<7`, `pytest>=8` — **no nested `-r`** (pip ≥ 26.3.1 resolves nested `-r` relative to the file's directory and fails hard) |
| `.gitattributes` | `* -text` — checkout never rewrites line endings, so the hash-pinned inputs stay byte-identical on Windows |
| `.github/workflows/windows-build.yml` | Reproducible CI pipeline (below) |

**To rebuild on any Windows 10/11 x64 machine:** install Python 3.13 x64,
clone the repo, run `packaging\windows\build_windows.bat` from Command
Prompt. Result: `dist\GovClaim-Studio-Windows-Portable.zip` +
`dist\BUILD_INFO.txt`.

**CI pipeline (workflow `Windows Portable Build`, id 453713929):**
checkout → setup-python 3.13 x64 (pip cache) → venv + deps (output teed
to the job summary) → **full test suite** → **DPAPI module test** →
**build bat + assemble** → **packaged-EXE E2E (17 checks)** → step
outputs surfaced as API-readable annotations + job summary → ZIP
artifact upload → commit `BUILD_INFO_WINDOWS.txt` (`[skip ci]`) →
optional **GitHub Release attach** (only when the `create_release`
dispatch input is set). Triggers: `push` to `arena/**` and
`workflow_dispatch`. *Why push-triggered:* the sandbox GitHub App token
cannot call the workflow-dispatch API (403, `actions:write`); runs
execute the pushed ref's own workflow file.

---

## 4. Deliverable C — actual Windows build + runtime test results

All results below are **Windows-native** (real `windows-latest` runner,
real packaged EXE started via the shipped START bat). Run
`49528832141` — **conclusion: success**, every step green
(preceded by the equally green run `49528181078` on `d27c60a`).

### 4.1 Test suite gate (run on Windows)

```
300 passed, 49 skipped in 43.83s   (Python 3.13.17, win32)
```

* The 49 skips are the `tests/private/` cases whose five patient bill
  PDFs and the workspace-only `PROJECT_INPUT_AUDIT.md` are **never
  distributed** (gitignored). They skip cleanly — **never counted as
  passes**. All distributable tests passed on Windows.
* Local Linux count reconciles exactly: **300 passed, 49 skipped,
  0 failed** (plus the 2 Windows-only packaging modules, which skip on
  Linux by design — combined run: 300 passed, 51 skipped).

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

### 4.3 Packaged-EXE end-to-end — 17/17 PASSED (actual Windows)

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
| 14 | **Phase 9.5 surfaces served by the bundle**: `/api/admin/status` → `default_pin` is `null` (no default PIN ever); `/api/settings` letterhead top 14 / bottom 18; `/api/rate-overrides?scheme=cghs` → `overrides`; `/api/local-rates` → `entries`; `/api/railway/custom-codes` → `codes` | ✅ |
| 15 | **Standard Government Bill on the packaged EXE**: JSON has `section_a` with 11 rows and `official_format` false; PDF endpoint returns a real `%PDF` with ≥1 page | ✅ |
| 16 | **Patient correction + undo**: correction saved (201, reason required); extraction snapshot still shows the original patient value; undo (200) leaves the correction row marked `reversed` | ✅ |
| 17 | **Hospital-format profiles**: propose → 201 `pending` → approve → 200 `approved` → list contains the approved profile; store lands at `%LOCALAPPDATA%\GovClaimStudio\hospital_profiles.json` and **never** inside the package (`…\data\` or stage dir) | ✅ |

Script-content guard: both bats are verified to contain **no
`powershell`/`pwsh`/`ExecutionPolicy` in executable lines** (comments may
state they are *not* used) and no `python.exe` invocation.

---

## 5. Frozen-path & asset handling (code changes in Phase 10)

| Concern | Development (unchanged, byte-identical) | Frozen build |
| --- | --- | --- |
| Claims | `<repo>/data/claims` | `%LOCALAPPDATA%\GovClaimStudio\claims` |
| Railway catalogue (user-imported) | `<repo>/data/catalogue/railway_rates.json` | `%LOCALAPPDATA%\GovClaimStudio\catalogue\` |
| DPAPI key | `%LOCALAPPDATA%\GovClaimStudio\claim_key.bin` | same |
| PID file (for STOP bat) | n/a | `%LOCALAPPDATA%\GovClaimStudio\govclaim.pid` (written only when `sys.frozen`) |
| CGHS catalogue (read-only) | `<repo>/data/catalogue/cghs_rates.json` | bundled copy under `_MEIPASS/data/catalogue` |
| Static UI | `<repo>/app/static` | bundled `_MEIPASS/app/static` |
| PDF fonts | `<repo>/data/fonts` (DejaVu Sans/Bold/Mono + license committed) | bundled `_MEIPASS/data/fonts` |
| **Hospital-format profiles (Phase 9.6)** | `<repo>/data/hospital_profiles.json` (dev default) | `%LOCALAPPDATA%\GovClaimStudio\hospital_profiles.json` |
| **Extraction config (Phase 9.6, optional)** | `<repo>/data/extraction_config.json` (dev default) | `%LOCALAPPDATA%\GovClaimStudio\extraction_config.json` |

All redirection lives in `app/paths.py` (`is_frozen`, `resource_root`,
`user_data_dir`, `claims_dir`, `railway_catalogue_file`,
`pid_file_path`); Phase 9.6 stores call `user_data_dir()` so frozen and
development layouts stay consistent. Browser auto-open and PID-file
writing activate only when frozen; `GOVCLAIM_NO_BROWSER=1` disables the
browser (CI never needed it — the runner reported no open failure).
Dynamic imports (pdfgen, extraction, portal, rates, duplicates,
railway_rates, standard_bill — all function-level) are covered by
analysis **and** the explicit hiddenimports list in the spec.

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
  hospital-user guide: what it does, start/stop, data location, security
  facts, limitations, troubleshooting) + `BUILD_INFO.txt`.

---

## 7. Build & release facts (exact)

```
zip_name        : GovClaim-Studio-Windows-Portable.zip
zip_size_bytes  : 38184797
zip_sha256      : d68259061f8cb20dfa7f2f8ac09adb2da53e9690939f64f55abd19c6da20658e
zip_entries     : 653
built_utc       : 2026-12-15 11:25:57Z
git_commit      : 01a12f3de797842cc4e469ef09e9030bc9ba7120
python          : 3.13.17 (AMD64)
pyinstaller     : 6.22.3
mode            : onedir (console)
target_platform : Windows 10/11 x64
bind_address    : 127.0.0.1 only
user_data       : %LOCALAPPDATA%\GovClaimStudio
encryption      : AES-256-GCM key wrapped by Windows DPAPI (CurrentUser)
```

Source of truth in-repo: `BUILD_INFO_WINDOWS.txt` (refreshed by each
green run — at report time: run `49530001286`, built
2026-12-15 11:32:44Z, size 38,185,895 B, sha256
`1838df9fe8db0775c88845eef6723934cb1f2d26eae060c584381ad81dbce401`).
ZIP delivery: Actions artifact on the verifying run (no release
created in this pass — see §2).

---

## 8. Linux-only results (kept strictly separate)

| Gate | Result |
| --- | --- |
| Full suite after all Phase 10 changes (`tests`) | **300 passed, 49 skipped, 0 failed** (~37 s) — the 49 skips are the private-input tests, never counted as passes |
| Windows-only packaging modules on Linux (`packaging/windows/tests`) | **2 skipped by design** (platform guard); combined run: 300 passed, 51 skipped |
| e2e script parse after edits | `ast.parse` clean; docstring is raw (no SyntaxWarning) |

The Windows-only modules (`test_dpapi_windows.py`, `test_exe_e2e.py`)
skip on Linux — they are never counted as passes outside Windows.

---

## 9. Honesty statement — what is Windows-verified and what is not

**Windows-verified (actually executed on `windows-latest` against the
packaged EXE):** the full distributable suite (**300 passed, 49
skipped**), all 6 DPAPI checks, the PyInstaller build + assembly +
ZIP + SHA-256, and all **17** packaged-EXE E2E checks — runs
`49528181078` and `49528832141` (conclusions: success).

**Not verifiable headless (stated plainly):**
* **Browser GUI open** — the runner has no visible desktop. Check 3
  proves the URL message is shown and `webbrowser.open` returned success
  (no failure line); an actual browser window appearing on a hospital
  monitor is not something a headless CI can observe.
* **Visual PDF appearance** — text content (banners, annexures, item
  rows, Sections A–E) is asserted via pdfplumber; pixel-level rendering
  is not.
* **CGHS bill *PDF* upload on Windows** — the repository contains no
  distributable CGHS-format synthetic bill builder (the five real CGHS
  bills are private and excluded by mandate). On Windows, CGHS upload
  capability is covered by the suite's extract-endpoint tests; the
  packaged-EXE upload+extract flow is exercised end-to-end with the
  Railway synthetic fixture, and CGHS save/reopen/PDF is exercised with
  a deterministic extraction snapshot. No claim is made beyond this.
* **Bundled OCR** — not shipped: no offline OCR runtime/language data is
  packaged (no engine is available to bundle honestly); text-layer
  extraction only, as documented in the README.
* **This sandbox is Linux** — no Linux-produced file is presented as a
  verified Windows executable; every Windows claim above comes from the
  named GitHub Actions run. Artifact/log blob hosts are blocked from
  this sandbox (EOF), so verification read the API annotations and job
  summary instead.

**Iteration log (all on the real Windows runner — failures fixed, never
worked around):** run history from first trigger to green on this
branch:
`49523700788`/`49523706965` pip 26.3.1 resolves the nested `-r` in
`requirements-build.txt` relative to `packaging/windows/` →
`49524826133` diagnostics tee added, root cause captured in the job
summary →
`49525601414` `pytest` absent from CI tooling (it lived only in the
proven branch's `requirements-build.txt`, which the merge had dropped) →
`49527234633` preservation tests failed on Windows-only CRLF checkout
(`.gitattributes` had been dropped by the same merge) →
`49528181078` **first full green** →
`49528832141` **full green on the final code commit** (raw docstring,
no warning) →
`49530001286` **full green on the report commit** (suite 300 passed / 49
skipped; e2e 17/17). Raw step outputs remain readable via the run's API
annotations/job summary; raw log download hosts are blocked from this
sandbox.

**Why those files were stale:** PR #2 merged `arena/188bdcde` into
`main` *before* that branch's final packaging fixes landed. This branch
(from `main`) therefore started without `.gitattributes`, with the
pre-fix bats/tests, and with the old `requirements-build.txt`. All of
them were ported byte-identical from the proven branch (whose Windows
run had already succeeded end-to-end) plus this branch's Phase 9.5/9.6
extensions — see commit `a06daff` and `d27c60a`.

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
   VERIFIED` / `DRAFT — RAILWAY FORMAT NOT VERIFIED`, the Standard
   Government Bill's `official_format: false`, and the footer "not an
   official government form" remain; **never submit generated PDFs as
   official claim forms**.
6. **Private inputs stay out of the release** — five patient bills,
   `PROJECT_INPUT_AUDIT.md`, private manifests, and all claim/key/runtime
   data are excluded from the ZIP (asserted in E2E step 0).
7. **Blockers unchanged:** base-rate column decision (user), Railway
   catalogue, Railway portal sample, CGHS portal-paste sample, final
   official PDF template, Railway bill PDFs.

**Stop point:** Phase 10 is complete — the portable ZIP is built and
fully verified on real Windows (run `49528832141`), facts are committed
(`BUILD_INFO_WINDOWS.txt`), and this report is committed. No release was
published in this pass (publishing requires an explicit user choice);
no unrelated features or redesign were undertaken.
