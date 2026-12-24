# Security Investigation Report — SentinelOne Detection on `GovClaim Studio.exe`

**Status: SECURITY BLOCKER — NOT SECURITY-CLEARED FOR PRODUCTION. SentinelOne clearance UNVERIFIED.**

This report documents the reported SentinelOne endpoint detection, the exact
build provenance we can establish, our source/behaviour audit, the corrective
build, and what remains unresolved. It does **not** claim that SentinelOne has
cleared any binary. No antivirus/EDR disabling, exclusions, or quarantine
restoration are recommended or performed.

---

## 1. Reported detection (as supplied by the user)

From the user's report of their Windows endpoint screenshot (the screenshot
image itself was not available as a workspace file, so no hash, threat ID or
rule name could be extracted from it):

| Item | Reported value |
| --- | --- |
| Product | SentinelOne (overall status shown as `SECURE`) |
| Threat History | `4` |
| Quarantined Files | `1` |
| Flagged file | `GovClaim Studio.exe` |
| Detection messages | `"Detected suspicious file"` and `"Suspicious file executed"` |
| Detection times | 24 December 2026, approximately 18:34–18:35 (user local time) |
| Detection name / Threat ID / classification | **Not available** in the supplied report |

**Not established:** the exact SHA-256 of the quarantined file, the SentinelOne
detection rule/Threat ID, and the behavioural telemetry that triggered it.
The user was not asked to disable SentinelOne or restore the quarantined file.

---

## 2. Provenance of the flagged executable

The user ran the root launcher `GovClaim Studio.exe` from the Windows portable
package. The code-identical launcher produced by our last release CI runs is:

| Field | Value |
| --- | --- |
| Last release CI run (before this investigation) | `51589143355` (commit `243f7c7`, ZIP SHA-256 `221a4096b3f879c0f3f5481c25e3e355429b8d163fa6af089d085dcd3a85b72e`, 48,929,378 bytes) |
| Immediately following code-identical provenance run | `51591778489` (commit `26db5d3`; no changes to `launcher.py`, `GovClaimStudio.spec` or runtime dependencies) |
| `GovClaim Studio.exe` (onefile launcher) | size `9,455,705` bytes, SHA-256 `6dd9fdc59d46442e5aee9098a1d391c1f7aef691e4bd34ddb9059304cf739e37` |
| `GovClaimStudio.exe` (onedir backend) | size `6,981,087` bytes, SHA-256 `e19737f49e216d6cdb9659fe58e7c000513eea1318ff09adda63eb1706719424` |
| Runtime/build versions in that build | Python 3.13.17 x64, PyInstaller 6.22.3, pdfplumber 0.11.11, cryptography 51.0.1, fpdf2 2.9.0, pypdfium2 5.16.0, Pillow 13.0.0, pdfminer.six 20260107 |

**Honest limitation:** the sandbox cannot download GitHub Actions blob-storage
artifact bytes, so we could not compute the hash of the user's quarantined
copy or compare it byte-for-byte with our CI output. The above is the exact
provenance of the launcher produced by CI from the same source; the user's
copy is *presumed* to be this build based on filename and timing, but that
presumption is **not** cryptographically confirmed.

---

## 3. Source and behaviour audit (what the flagged binary actually does)

Audited files: `packaging/windows/launcher.py`, `packaging/windows/GovClaimStudio.spec`,
`packaging/windows/assemble.py`, `packaging/windows/START_GOVCLAIM_STUDIO.bat`,
`packaging/windows/STOP_GOVCLAIM_STUDIO.bat`, `app/server.py`, `app/crypto.py`,
`app/entry_guard.py`, `app/paths.py`, `entry.py`, `requirements.txt`,
`packaging/windows/requirements-build.txt`.

**Observed legitimate behaviours:**

- **Packaging:** PyInstaller 6.22.3 onedir backend; the flagged launcher was
  built with `exclude_binaries=False` (**onefile**), `upx=False`, `console=False`,
  using PyInstaller's pre-compiled unsigned Windows bootloader.
- **Startup:** `CreateMutexW`/`ReleaseMutex`/`CloseHandle` (kernel32) named
  mutex `Local\GovClaimStudio_OneClick_Launcher`; `CreateWindowExW`,
  `RegisterClassW`, `GetMessageW`, `MessageBoxW` (user32) small status window
  with `Exit GovClaim Studio` button; `ctypes.WINFUNCTYPE` WndProc callback.
- **Process creation:** `subprocess.Popen` of the bundled sibling backend with
  `CREATE_NO_WINDOW`, stdout/stderr redirected to
  `%LOCALAPPDATA%\GovClaimStudio\logs\backend.log`; health polling of
  `http://127.0.0.1:8765/api/health`; `webbrowser.open()` to open the default
  browser.
- **Shutdown:** `proc.terminate()` and, only if that fails, `taskkill /PID <exact pid> /T /F`
  on that child only; `STOP_GOVCLAIM_STUDIO.bat` kills only the recorded PID
  (falling back to `taskkill /IM GovClaimStudio.exe /T /F`, never `python.exe`).
- **File-system writes:** `%LOCALAPPDATA%\GovClaimStudio\` only —
  `claims/` (AES-256-GCM encrypted JSON), `claim_key.bin` (DPAPI-wrapped key
  via ctypes `CryptProtectData`/`CryptUnprotectData`), `catalogue/`,
  `govclaim.pid`, `logs/`. No startup folder, Run key, scheduled task, service
  or other persistence. No registry writes. Before this fix, the onefile
  bootloader also created `%TEMP%\_MEIxxxxxx` and deleted it on exit.
- **Network:** loopback `127.0.0.1:8765` only; no outbound network calls from
  the application (browser auto-open invokes the OS default browser only).
- **Obfuscation:** none — plain Python source, `upx=False`, no packing or
  encrypted strings beyond DPAPI protection of the user's encryption key.

**Known PyInstaller/EDR interaction (documented upstream):** PyInstaller ships
a shared pre-compiled bootloader used by both legitimate applications and
malware; in onefile mode it extracts a compressed embedded archive into a
temporary `_MEIxxxxxx` directory and runs/loads code from there, which is a
well-known heuristic trigger for endpoint security [3](https://pyinstaller.org/en/stable/operating-mode.html)
[2](https://pyinstaller.org/en/stable/advanced-topics.html?highlight=bootloader)
[1](https://callables.app/blog/pyinstaller-exe-flagged-as-virus). An unsigned
new executable also has no publisher reputation [5](https://synvan.com/posts/python-to-exe/).
These are **hypotheses for the heuristic trigger**, not a vendor classification.

**Dependency vulnerability check (pinned versions installed in CI):**
Pillow 13.0.0 is the fixed version for CVE-2026-112391 (PdfParser recursion
DoS) [2](https://cvefeed.io/vuln/detail/CVE-2026-112391); fpdf2 2.9.0 is above
the fixed 2.8.8 line for CVE-2026-114609 / CVE-2026-114610 [1](https://cvebrief.com/archive/cves/vendor/py-pdf/).
No known malicious component was found in our source or pinned dependency
set; this is **not** a substitute for an actual SentinelOne determination.

---

## 4. Corrective build (legitimate architectural change, not evasion)

Without disguising behaviour or disabling any security control, we removed the
biggest documented PyInstaller heuristic trigger:

1. **Both EXEs are now onedir** (`exclude_binaries=True`,
   `COLLECT(backend_exe, launcher_exe, ...)`): no compressed embedded archive
   inside `GovClaim Studio.exe`, no `%TEMP%\_MEIxxxxxx` extraction, no
   onefile parent/child bootloader process. Launcher size dropped from
   `9,455,705` to `2,028,622` bytes; ZIP size from `48.93 MB` to `41.51 MB`.
2. **Exact dependency pinning** in `packaging/windows/requirements-build.txt`
   for reproducible, auditable builds.
3. **Preserved unchanged:** Owner authentication, CSRF, AES-256-GCM +
   DPAPI encryption, single-instance kernel32 mutex, `127.0.0.1`-only bind,
   hidden backend, diagnostic logs, browser auto-open, status window with
   `Exit GovClaim Studio`, in-app Exit control, STOP shortcut and all audit
   controls.

**Corrected build verified on genuine Windows CI:**
- Run `51593685089`, commit `010a2c5` — **all steps green**, including 13/13
  packaged-EXE end-to-end checks, full Windows pytest gate (only the 3 known
  absent-input failures) and all actual-Windows DPAPI checks; 0 failure
  annotations.
- Portable ZIP: `41,506,583` bytes, SHA-256
  `1464f90372536ee151da65f3b0d1dfff159477abf32c020dc02492a91e706e93`,
  694 entries, CRC verified.
- `GovClaim Studio.exe`: `2,028,622` bytes, SHA-256
  `f67b94fb046e919c439d39b034efb9dc98053f4fc4b04b0bf142bda6d8d8e248`.
- `GovClaimStudio.exe`: `6,981,087` bytes, SHA-256
  `305c0380ef5f17333606ec035392a55ec1c556e7e5046f20169cd5fce1b721de`.
- Download: `https://github.com/v8byvishal/GovClaim-Studio/actions/runs/51593685089`
  → **Artifacts → GovClaim-Studio-Windows-Portable**.

---

## 5. Publisher identity and Authenticode signing

**UNAVAILABLE — NOT SOLVED.** There is no legitimate organization-controlled
code-signing certificate (`.pfx`/`.p12`, HSM/KMS or CI secret) available in
this repository, workspace, environment or GitHub Actions configuration;
`signtool` is not available in the Linux build sandbox. We did not invent a
publisher identity, use a self-signed certificate as a trust claim, or use
anyone else's certificate.

To establish publisher trust, the organization must obtain an OV/EV
Authenticode code-signing certificate in its own legal name and sign both
`GovClaim Studio.exe` and `GovClaimStudio.exe` with a timestamped signature
in the Windows build (`signtool sign /tr ... /td sha256 /fd sha256`), then
validate with `signtool verify /pa /v`. Until that is done, **both executables
are unsigned** and have no Authenticode publisher reputation.

---

## 6. Actual security determination — UNVERIFIED

| Required check | Status |
| --- | --- |
| Exact flagged binary hash/size comparison | **UNVERIFIED** (quarantined hash not obtainable here; CI provenance documented) |
| SentinelOne detection name, Threat ID, classification, behaviour | **UNVERIFIED** (no SentinelOne console/licensed endpoint in this environment) |
| Scan of final EXE and extracted package by SentinelOne | **UNVERIFIED** (no SentinelOne product or third-party AV/VT scanner available in this environment; exact final CI bytes were later retrieved via GitHub `git/blobs` and SHA-256 verified, see section 8, but never security-scanned) |
| Vendor false-positive / malicious-component determination | **UNVERIFIED** |
| Code signature valid and identifying real publisher | **NOT AVAILABLE** (unsigned; no org certificate) |
| Build provenance and integrity of corrected build | **VERIFIED** (run `51593685089`, SHA-256 above) |
| Windows runtime + 13 packaged-EXE checks | **VERIFIED PASS** (run `51593685089`) |

**Official resolution path (no endpoint weakening):** the authorized
SentinelOne/IT administrator should retrieve the detection name, Threat ID,
hash and behavioural details from the SentinelOne console and submit the exact
SHA-256 `6dd9fdc59d46442e5aee9098a1d391c1f7aef691e4bd34ddb9059304cf739e37`
(and, if testing the corrected build,
`f67b94fb046e919c439d39b034efb9dc98053f4fc4b04b0bf142bda6d8d8e248`) to
SentinelOne support / Threat Projection Services for a vendor classification
and, if confirmed false positive, a hash-based clearance. Any future rebuild
produces a new hash and must be re-evaluated; code signing with a real
organization certificate is the durable publisher-trust fix.

---

## 7. Release acceptance decision

**NOT ACCEPTED AS A SECURITY-CLEARED RELEASE.** The corrected build fixes documented
startup/runtime functionality and removes the onefile extraction trigger, but
**SentinelOne validation and Authenticode signing remain UNVERIFIED /
unavailable**. Do not treat passing Windows CI as proof that endpoint security
will accept the binary, and do not promise zero detections.

---

## 8. Addendum — final per-user installer build (run `51598683316`, commit `1cc56aa`)

After the corrected onedir architectural change, installer packaging was added
(Inno Setup 6, per-user `%LOCALAPPDATA%\Programs\GovClaim Studio`, Desktop and
Start Menu shortcuts, HKCU uninstaller, no Run-key/service persistence). The
final Windows x64 build and full installer E2E (9 checks) plus packaged-EXE E2E
(13 checks) passed in **run `51598683316`, commit
`1cc56aa69d170e4aee5d3194c2bba52db27e3688`**; byte-exact CI output was
retrieved through GitHub `git/blobs` transfer notices and SHA-256 verified.

| Final artifact | Size (bytes) | SHA-256 |
| --- | ---: | --- |
| `GovClaim-Studio-Setup.exe` (Inno Setup stub + embedded onedir payload) | 31,190,971 | `0c97516c9751260fc86fba799af76e67416ebd4bd4ec4b033567142c4dee53ef` |
| `GovClaim-Studio-Windows-Portable.zip` (694 entries, CRC OK) | 41,507,264 | `a088c8bb70eafec654bdc162b324518840153e0393968e457513d17a323c40e2` |
| Embedded `GovClaim Studio.exe` (onedir launcher, x64) | 2,028,622 | `70234e027d9440d49df21d814bb880c645bdbab4728da633f44df88a4c5a64cc` |
| Embedded `GovClaimStudio.exe` (onedir backend, x64) | 6,981,087 | `d2f85f517d8e15e4962763f50668a74dd2c6ed3fa0973c6e8caf2301c107366c` |

**Unresolved security status for these exact final hashes:**

- **SentinelOne determination: UNVERIFIED.** No SentinelOne console/licensed
  scanner, vendor submission result, detection name, Threat ID, or hash-based
  clearance exists for the final installer or the two embedded EXEs. The
  original quarantined file's exact SHA-256 also remains unconfirmed.
- **Authenticode: NOT AVAILABLE.** Both embedded EXEs and the Inno Setup
  installer stub are unsigned; no organization-controlled OV/EV certificate is
  available. SmartScreen/EDR reputation cannot be established by a self-signed
  certificate.
- **No third-party AV/VT scan of the exact PE bytes** was possible in this
  environment (only build provenance, SHA-256 integrity and genuine Windows
  functional E2E were verified).

The authorised SentinelOne/IT administrator should submit the four exact hashes
above (plus the historically flagged
`6dd9fdc59d46442e5aee9098a1d391c1f7aef691e4bd34ddb9059304cf739e37`) for an
official classification. Any hash-based clearance applies only to that exact
hash; a rebuild invalidates it. Do not disable EDR, add exclusions, restore
quarantine, obfuscate or modify behaviour to evade detection.

*Claims produced by the application remain drafts requiring human verification.*
