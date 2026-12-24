# GovClaim Studio — Windows 10/11 x64 Installation & Usage Guide (English)

**Primary deliverable:** `GovClaim-Studio-Setup.exe` (per-user installer)
**Fallback:** `GovClaim-Studio-Windows-Portable.zip` (complete portable onedir package)

> **Security status — read before deployment:** These binaries are **unsigned**
> (no organization Authenticode certificate is available) and **SentinelOne
> clearance is UNVERIFIED**. A prior `GovClaim Studio.exe` build was flagged by
> SentinelOne on the user's endpoint. Do not treat a green functional test as
> endpoint-security approval, and do not disable antivirus/EDR or add exclusions
> to install this software. See `SECURITY_INVESTIGATION_REPORT.md` for the full
> unresolved security limitations. Claims produced by the app are drafts that
> require human verification.

---

## 1. Everyday installation (two double-clicks)

1. Download **`GovClaim-Studio-Setup.exe`** from the shared Google Drive folder
   and verify its SHA-256 if possible (see section 8).
2. **Double-click `GovClaim-Studio-Setup.exe` once.** A standard Windows setup
   wizard shows progress and a completion screen.
   - No administrator rights, Python, Node.js, Docker, CMD or PowerShell needed.
   - Choose **Install for me only** (the default; per-user installation).
   - Leave **Create a desktop shortcut** checked so the Desktop icon is created.
   - The application is installed under:
     `%LOCALAPPDATA%\Programs\GovClaim Studio`
   - No background Run registry key, service, or scheduled task is created.
3. When setup finishes, **double-click the `GovClaim Studio` Desktop icon**
   (also available from the Windows Start Menu → `GovClaim Studio`).
4. After a few seconds a small **"GovClaim Studio — Running"** status window
   appears and your default browser opens the application automatically at
   `http://127.0.0.1:8765/`. The local server listens on `127.0.0.1` only —
   other computers on the hospital network cannot reach it.

If your browser does not open automatically, copy `http://127.0.0.1:8765/`
from the status window into your browser.

**First-time owner setup:** saved claims and the in-app **Exit** control require
the Owner/Admin passphrase supplied for your installation (use **Owner unlock**
in the top bar). If no passphrase was configured, the application asks you to
set one on first launch.

## 2. Normal everyday use and closing

- Use the application in your browser as usual: CGHS General / Semi Private /
  Private ward rates, PDF extraction, claim drafting and PDF export.
- **To close completely:** click **Exit** in the application (after Owner
  unlock), or click **Exit GovClaim Studio** in the small status window and
  confirm **Yes**. Both stop the local backend, release port 8765, and leave
  your encrypted claims intact.
- Simply closing the browser tab does **not** stop the backend; use Exit.
- Double-clicking the Desktop icon while the app is already running is safely
  refused by the single-instance mutex — no second backend or duplicate port.
- No CMD, PowerShell, scripts, START/STOP batches or manual server commands are
  needed in everyday use.

## 3. Portable fallback (only if the installer cannot be used)

1. Extract the **entire** `GovClaim-Studio-Windows-Portable.zip` into one
   ordinary folder, e.g. `C:\Tools\GovClaim-Studio-Windows-Portable`.
2. Double-click `GovClaim Studio.exe` in that folder; the browser opens
   automatically. Use **Exit GovClaim Studio** in the status window to stop it.
3. Optional `START_GOVCLAIM_STUDIO.bat` / `STOP_GOVCLAIM_STUDIO.bat` shortcuts
   are provided but are **not** required.

Both the installer and the portable ZIP use the same onedir architecture:
`GovClaim Studio.exe` (64-bit windowed launcher), `GovClaimStudio.exe` (64-bit
hidden backend) and `_internal\` (bundled Python 3.13 x64 runtime, DLLs, static
files, PDF.js assets, CGHS catalogue and fonts). No onefile packaging.

## 4. Where your claims and settings live

All user data is stored **outside** the installation folder in your personal
Windows app-data directory:

```
%LOCALAPPDATA%\GovClaimStudio\
  claims\           AES-256-GCM encrypted claim JSON (one file per claim)
  claim_key.bin     encryption key protected by Windows DPAPI (CurrentUser)
  settings\         encrypted application settings
  catalogue\        optional imported Railway rates catalogue
  logs\             launcher.log, backend.log, server.log (for support)
  govclaim.pid      internal helper file
```

No real patient data, credentials, DPAPI keys or personal records are packaged
in the installer or ZIP. Because the data folder is separate, reinstalling or
upgrading the application **preserves** all claims, settings and logs.

## 5. Upgrades

Run `GovClaim-Studio-Setup.exe` again. It replaces the installed application
files and shortcuts in `%LOCALAPPDATA%\Programs\GovClaim Studio` while leaving
`%LOCALAPPDATA%\GovClaimStudio` untouched. Close the app with Exit before
upgrading. Your encrypted claims and settings reopen normally afterwards.

## 6. Uninstalling (claims are kept by default)

1. Windows **Settings → Apps → Installed apps → GovClaim Studio → Uninstall**,
   or Start Menu → `GovClaim Studio` → `Uninstall GovClaim Studio`.
2. The uninstaller removes the installed program files, Desktop/Start Menu
   shortcuts and its HKCU uninstall entry.
3. **Your encrypted claims, DPAPI key, settings and logs in
   `%LOCALAPPDATA%\GovClaimStudio` are NOT deleted.** This is intentional so
   that accidental uninstall never destroys hospital claim drafts.
4. **Optional data removal:** only if you are certain you no longer need any
   saved claims, back them up first and then delete the folder
   `%LOCALAPPDATA%\GovClaimStudio` manually. The uninstaller never does this
   silently. Deleting `claim_key.bin` without a key backup makes existing
   encrypted claim files unreadable.

## 7. Troubleshooting

| Symptom | What to do |
| --- | --- |
| Windows SmartScreen / Defender / SentinelOne warning | **Stop.** Do not disable your security software or add exclusions. Escalate to your authorized IT/SentinelOne administrator with the hash from section 8 and `SECURITY_INVESTIGATION_REPORT.md`. |
| "already running" | Exit via the status window or in-app Exit, then double-click the Desktop icon again. |
| Error dialog on launch | Note the message and share `%LOCALAPPDATA%\GovClaimStudio\logs\launcher.log` and `backend.log` with support. |
| Browser did not open | Copy `http://127.0.0.1:8765/` from the status window into your browser. |
| PDF shows boxes instead of ₹ | Reinstall (or re-extract the full ZIP); bundled DejaVu fonts are missing. |
| Port 8765 busy | Another copy may still be running; use Exit or the status window Exit button. |

## 8. Integrity verification (SHA-256)

Compare downloaded file hashes against `GovClaim-Studio-Windows-Release-SHA256.txt`:

| File | Size (bytes) | SHA-256 |
| --- | ---: | --- |
| `GovClaim-Studio-Setup.exe` | 31,190,971 | `0c97516c9751260fc86fba799af76e67416ebd4bd4ec4b033567142c4dee53ef` |
| `GovClaim-Studio-Windows-Portable.zip` | 41,507,264 | `a088c8bb70eafec654bdc162b324518840153e0393968e457513d17a323c40e2` |
| `GovClaim-Studio-Source-Release-SecurityFix.zip` | 2,449,930 | `7f7fdb03a481bb997e9c8e43ca2c182fc3ea9855b093d8eab10db2b477dce176` |

On Windows, verify with:

```
certutil -hashfile "%USERPROFILE%\Downloads\GovClaim-Studio-Setup.exe" SHA256
```

A matching hash proves byte-for-byte integrity of the download; it does **not**
constitute antivirus clearance or a digital signature.

---

*Build provenance: genuine Windows x64 CI run `51598683316`, commit
`1cc56aa69d170e4aee5d3194c2bba52db27e3688` (Python 3.13.17, PyInstaller
6.22.3, onedir, Inno Setup 6). See `WINDOWS_INSTALL_TEST_REPORT.md` for actual
Windows test evidence and `SECURITY_INVESTIGATION_REPORT.md` for unresolved
security limitations.*
