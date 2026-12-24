# GovClaim Studio — Windows Installer & Runtime Test Report

**Verdict (functionality only): PASS on genuine Windows x64 CI.**
**Security release status: BLOCKED / UNVERIFIED** — unsigned binaries;
SentinelOne determination for the final installer and its embedded EXEs is
**UNVERIFIED**. See `SECURITY_INVESTIGATION_REPORT.md`. Passing CI is **not**
endpoint-security clearance.

---

## 1. Exact build / test provenance

| Item | Value |
| --- | --- |
| Workflow | `Windows Portable Build` (`.github/workflows/windows-build.yml`) |
| Genuine Windows run | `51598683316` (`windows-latest`, Windows x64) |
| Commit | `1cc56aa69d170e4aee5d3194c2bba52db27e3688` on `arena/b91d62fe-govclaim-studio` |
| Python / PyInstaller | Python 3.13.17 x64 / PyInstaller 6.22.3 |
| Packaging mode | **onedir** for both EXEs (never onefile), Inno Setup 6 per-user installer |
| Pinned dependencies | `pyinstaller==6.22.3 pdfplumber==0.11.11 cryptography==51.0.1 fpdf2==2.9.0 pypdfium2==5.16.0 pillow==13.0.0 pytest==9.2.0 pdfminer.six==20260107` |
| Reconciliation | Source release `be191d2` (SecurityFix docs/source ZIP) + Windows onedir build `010a2c5`; installer packaging commits `eeaec53`..`1cc56aa` add installer build/tests only — no incompatible or older runtime files |
| Source of delivered bytes | Exact CI bytes retrieved through GitHub `git/blobs` notices from run `51598683316` and **SHA-256 verified** locally |

### Delivered binary hashes (verified byte-for-byte)

| File | Size (bytes) | SHA-256 |
| --- | ---: | --- |
| `GovClaim-Studio-Setup.exe` | 31,190,971 | `0c97516c9751260fc86fba799af76e67416ebd4bd4ec4b033567142c4dee53ef` |
| `GovClaim-Studio-Windows-Portable.zip` (694 entries, CRC OK) | 41,507,264 | `a088c8bb70eafec654bdc162b324518840153e0393968e457513d17a323c40e2` |
| `GovClaim-Studio-Source-Release-SecurityFix.zip` (158 entries) | 2,449,930 | `7f7fdb03a481bb997e9c8e43ca2c182fc3ea9855b093d8eab10db2b477dce176` |
| Embedded `GovClaim Studio.exe` (PE x64 `0x8664`) | 2,028,622 | `70234e027d9440d49df21d814bb880c645bdbab4728da633f44df88a4c5a64cc` |
| Embedded `GovClaimStudio.exe` (PE x64 `0x8664`) | 6,981,087 | `d2f85f517d8e15e4962763f50668a74dd2c6ed3fa0973c6e8caf2301c107366c` |

The installer stub `GovClaim-Studio-Setup.exe` is the standard 32-bit Inno
Setup 6 bootstrapper (`PE 0x14c`) which installs the 64-bit onedir application
on Windows 10/11 x64.

---

## 2. Genuine Windows CI steps — all green

1. **Test suite (Linux-equivalent gate, run on Windows): PASS** — only the 3
   documented absent-input preservation failures (no private bill PDFs in CI).
2. **DPAPI verification on actual Windows: PASS** —
   `packaging/windows/tests/test_dpapi_windows.py`.
3. **Build portable EXE + assemble ZIP: PASS** — 694 entries, CRC verified.
4. **Build per-user Windows installer (Inno Setup): PASS** — `ISCC.exe`
   compiled `GovClaimStudio.iss` into `GovClaim-Studio-Setup.exe`.
5. **Windows installer end-to-end (9 checks): PASS** —
   `packaging/windows/tests/test_installer_e2e.py` executed the **actual
   compiled installer** on Windows x64.
6. **Report binary provenance and hashes: PASS**.
7. **Packaged-EXE end-to-end (13 checks): PASS** —
   `packaging/windows/tests/test_exe_e2e.py`.
8. **Upload portable ZIP / installer artifacts + publish blobs: PASS**.

---

## 3. Installer end-to-end checks (actual `GovClaim-Studio-Setup.exe`)

Executed with `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-` in a fresh
per-user profile state; shortcuts resolved with `IShellLinkW`/`IPersistFile`
COM, no PowerShell:

| # | Check | Result |
| --- | --- | --- |
| 1 | Fresh per-user install under `%LOCALAPPDATA%\Programs\GovClaim Studio`; both EXEs, `_internal/app/static/index.html`, local PDF.js, `cghs_rates.json`, `app.py`, `original_legacy_app.zip` and bundled fonts present | PASS |
| 2 | Desktop shortcut `GovClaim Studio.lnk` and Start Menu shortcut resolve to installed `GovClaim Studio.exe`; HKCU `Uninstall` entry (`DisplayName`, `UninstallString`) and `unins*.exe` present | PASS |
| 3 | First launch **via the Desktop shortcut**: `/api/health` ready, `launcher.log` confirms backend ready and default-browser open requested, only `127.0.0.1:8765` listening (no `0.0.0.0`/`[::]`), duplicate launch refused with still only one listener | PASS |
| 4 | Owner login + CSRF, `/` UI markers for both schemes and Exit control, local PDF.js `pdf.min.js` and `pdf.worker.min.js` HTTP 200, CGHS `CN003 × 2` = `700.00 × 2 = 1,400.00` for General, Semi Private and Private wards with correct ward rate columns | PASS |
| 5 | Synthetic Railway PDF extraction (patient/bill identifiers), encrypted CGHS claim save, `__gcs_enc` AES-256-GCM ciphertext in `%LOCALAPPDATA%\GovClaimStudio\claims\cghs\`, DPAPI `claim_key.bin` outside the install directory | PASS |
| 6 | In-app Exit (`POST /api/app/exit`) stopped launcher and backend, released port 8765, removed `govclaim.pid`, no `GovClaimStudio.exe` in `tasklist` | PASS |
| 7 | Relaunch via Desktop icon: no port conflict or duplicate process; encrypted claim reopens decrypted; clean Exit | PASS |
| 8 | Reinstall/upgrade over existing install: installation succeeded, encrypted claim preserved and still readable after relaunch + login | PASS |
| 9 | Uninstaller (`/VERYSILENT`): removed installed app files, Desktop and Start Menu shortcuts and HKCU uninstall entry; **did not delete** claims, `claim_key.bin` or logs | PASS |

No missing DLL, missing Python runtime, missing static resource, or port-conflict
error occurred in any installer check.

---

## 4. Packaged portable EXE checks (13 checks)

The same onedir binaries were additionally tested from the portable ZIP in run
`51598683316`: hidden backend (`CREATE_NO_WINDOW`), `127.0.0.1` bind, browser
open once, local PDF.js/both URL schemes, synthetic Railway/CGHS PDF extraction,
owner + CSRF saves, `CN003 × 2` all wards `700.00 × 2 = 1,400.00`, STOP/restart
and encrypted reopens, DPAPI `claim_key.bin` and `__gcs_enc`/`A256GCM` claims
only under `%LOCALAPPDATA%\GovClaimStudio`, PDF banners/annexures, tampered
record rejection, in-app Exit releasing port 8765 and exiting both EXEs, and
duplicate-launch refusal. **All 13 passed.**

---

## 5. Scope and limitations of this report

- Tests ran on genuine Windows x64 GitHub Actions runners (`windows-latest`),
  not on the user's private hospital endpoint. Windows 10 and Windows 11 share
  the same x64 ABI used here; a separate on-premise Windows 10/11 pilot has not
  been performed.
- Installer checks used silent flags; the wizard's visual progress/completion
  screens are standard Inno Setup 6 modern wizard pages configured in
  `GovClaimStudio.iss` and were not screenshot-verified.
- **Endpoint security NOT verified:** no SentinelOne scan, no vendor Threat ID
  or classification, no Authenticode signature/timestamp, and no third-party
  AV/virus-total scan of the final installer or embedded EXEs was available in
  this environment. Do not deploy to production hospital endpoints until the
  authorized SentinelOne/IT owner obtains an official determination for the
  exact hashes in section 1.
- No antivirus/EDR controls were disabled, no exclusions were added, and no
  quarantine restoration or behavioural evasion was attempted.
