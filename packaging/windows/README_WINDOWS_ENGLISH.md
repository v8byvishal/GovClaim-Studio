# GovClaim Studio — Windows Portable Edition

**Simple guide for a hospital PC. No programming knowledge needed.**

---

## 1. Open the application (one double-click)

1. Extract the **full** portable ZIP into one normal folder, for example
   `C:\Tools\GovClaim-Studio-Windows-Portable`.
2. Double-click **`GovClaim Studio.exe`** in that folder.
3. Wait a few seconds. A small **"GovClaim Studio — Running"** window appears
   and your default browser opens the application automatically.

You do **not** need CMD, Python, Node.js, Docker, PowerShell or administrator
rights. No black command window stays open during normal use.

> The application runs **only on this computer** (`http://127.0.0.1:8765/`).
> Other computers on the hospital network cannot reach it.

If the browser does not open by itself, the running window shows the address
`http://127.0.0.1:8765/` — you can copy it into your browser.

## 2. Close the application (no hidden background server)

Choose whichever is easiest:

- Click **`Exit GovClaim Studio`** inside the application (confirm when asked), **or**
- Click **`Exit GovClaim Studio`** in the small "GovClaim Studio — Running"
  window and choose **Yes**, **or**
- Close that small "GovClaim Studio — Running" window and choose **Yes**, **or**
- Double-click **`STOP_GOVCLAIM_STUDIO.bat`** (optional shortcut).

Only the GovClaim Studio server is stopped — no other programs are touched,
and port 8765 is released. You can double-click `GovClaim Studio.exe` again
at any time.

**Do not just close the browser tab** without exiting — use one of the options
above so the application stops cleanly.

## 3. First-time owner setup

Saved Bills and Exit from inside the browser require the Owner/Admin passphrase
provided for your installation (unlock via **Owner unlock** in the top bar).
The launcher's own **Exit GovClaim Studio** window button needs no passphrase.

## 4. Where your data is stored

Saved claims, settings, the DPAPI-protected encryption key, diagnostic logs
and the stop-helper PID file live **outside** this folder, in your personal
Windows folder:

```
%LOCALAPPDATA%\GovClaimStudio\
```

- `claims\` — your encrypted claim files (AES-256-GCM)
- `claim_key.bin` — encryption key protected by Windows DPAPI (CurrentUser)
- `catalogue\` — any Railway rates catalogue you import
- `logs\` — `launcher.log`, `backend.log`, `server.log` (for support)
- `govclaim.pid` — helper file used by `STOP_GOVCLAIM_STUDIO.bat`

Because data lives outside the application folder, you can delete or update
this folder freely without losing claims. No claims, keys or patient PDFs are
inside the portable ZIP.

## 5. Security facts

- Owner/Admin authentication, CSRF protection, AES-256-GCM encrypted storage
  and loopback-only binding (`127.0.0.1`) are all active.
- CGHS rates come directly from the three authoritative ward master workbooks
  (General / Semi Private / Private). No multipliers or invented rates.
- Railway rates stay pending until the official catalogue is imported.
- Preserved legacy archive `reference\original_legacy_app.zip` is checked at
  startup and must never be extracted or run.

## 6. If something goes wrong

The application shows a readable error message and writes details to
`%LOCALAPPDATA%\GovClaimStudio\logs\`:

| Symptom | What to do |
| --- | --- |
| "already running" | Use the "GovClaim Studio — Running" window to exit, then start again. |
| Error dialog on start | Note the message; share `logs\launcher.log` and `logs\backend.log` with support. |
| Browser does not open | The running window shows `http://127.0.0.1:8765/`. |
| Windows SmartScreen warning | This build is unsigned; choose "More info" → "Run anyway" **only** if you trust the source. |
| PDF shows boxes instead of ₹ | Re-extract the full ZIP (bundled DejaVu fonts are missing). |

## 7. Files in this package

| File | Purpose |
| --- | --- |
| `GovClaim Studio.exe` | **Double-click this to open the app** |
| `GovClaimStudio.exe` | Local application engine (started automatically; do not run directly) |
| `_internal\` | Bundled Python runtime and application resources (do not edit) |
| `START_GOVCLAIM_STUDIO.bat` | Optional start shortcut (calls `GovClaim Studio.exe`) |
| `STOP_GOVCLAIM_STUDIO.bat` | Optional stop shortcut |
| `README_WINDOWS_ENGLISH.md` | This guide |
| `BUILD_INFO.txt` | Build date, version and checksums |

---
*Claims produced are drafts requiring human verification.*
