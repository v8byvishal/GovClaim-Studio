# GovClaim Studio — Windows Portable Edition

**Plain-English guide for a hospital PC. No programming knowledge needed.**

---

## 1. What this is

GovClaim Studio is a local application that prepares draft medical-claim
documents from scanned hospital bills. This package contains everything it
needs to run on a Windows PC:

- **No Python, Node, Docker, Git, or internet connection is required.**
- **No administrator (admin) rights are required.**
- Nothing is installed system-wide. Everything runs from this folder.

What it does (all offline, on this computer only):

- Reads patient and bill details from uploaded hospital-bill PDFs
  (11 key facts, with evidence you can review).
- Prepares CGHS and Railway **draft** claim documents (clearly marked
  as drafts for human verification).
- Records corrections with a reason and keeps every original value.
- Produces the **Standard Government Bill** (a uniform internal bill
  with Sections A–E) as PDF for review.

What it does (all offline, on this computer only):

- Reads patient and bill details from uploaded hospital-bill PDFs
  (11 key facts, with evidence you can review).
- Prepares CGHS and Railway **draft** claim documents (clearly marked
  as drafts for human verification).
- Records corrections with a reason and keeps every original value.
- Produces the **Standard Government Bill** (a uniform internal bill
  with Sections A–E) as PDF for review.

## 2. Requirements

- Windows 10 or 11, 64-bit (any modern hospital desktop or laptop).
- Nothing else.

## 3. How to start

1. Extract the **full** zip file to a normal folder, e.g.
   `C:\Tools\GovClaim-Studio-Windows-Portable`.
2. Keep the folder structure — do not move `GovClaimStudio.exe` out on its own.
3. Double-click **`START_GOVCLAIM_STUDIO.bat`**.
4. A black console window opens (this is normal — keep it open) and your
   default web browser opens the application at
   **http://127.0.0.1:8765/**.
5. If the browser does not open by itself, open it manually and type that
   address.

> The application runs **only on this computer** (address `127.0.0.1`).
> Other computers on the hospital network cannot reach it.

## 4. How to stop

- Double-click **`STOP_GOVCLAIM_STUDIO.bat`**, **or**
- simply close the black console window.

`STOP_GOVCLAIM_STUDIO.bat` stops **only** GovClaim Studio. It never touches
other programs, never asks for admin rights, and uses no PowerShell.

## 5. Where your data is stored

All your saved claims, settings and the encryption key live **outside**
this package, in your personal Windows folder:

```
%LOCALAPPDATA%\GovClaimStudio\
```

- `claims\` — your encrypted claim files
- `claim_key.bin` — the encryption key, protected by Windows itself (DPAPI)
- `catalogue\` — any Railway rates catalogue you import
- `govclaim.pid` — a small helper file used to stop the app cleanly

Because the data lives here, you can delete or update the application
folder freely — **your claims are never inside it** and never appear in a
copy of this zip.

## 6. Security facts

- Your data is encrypted with **AES-256-GCM**. The key is protected by
  **Windows DPAPI for your Windows user account** — it cannot be read by
  other users or copied to another PC and used there.
- The application listens on **127.0.0.1 only** — no network exposure.
- The package contains **no** patient data, no claims, no keys, and no
  private test files.

## 7. Known limitations (unchanged from the source project)

- The Semi-Private ward **base-rate column is unconfirmed** — base-rate
  ward calculations stay disabled.
- Production **CGHS rate calculations are disabled** (raw rates only).
- **Railway rate catalogue and Railway portal mappings are pending** samples.
- **CGHS portal mappings are pending** a portal sample.
- **All PDFs produced are drafts for human review — never submit them as
  official claim forms without verification.**
- Rates are never invented or unlocked by the packaging step.

## 8. Troubleshooting

| Symptom | What to do |
| --- | --- |
| "port already in use" | Another copy may already be running — run `STOP_GOVCLAIM_STUDIO.bat`, then start again. |
| Browser does not open | Visit http://127.0.0.1:8765/ manually. |
| Windows SmartScreen warning | This is an unsigned application; choose "More info" → "Run anyway" **only** if you obtained this zip from your trusted source. |
| Window flashes and closes | Read the message; re-extract the full zip (files may be missing). |
| PDF shows boxes instead of ₹ | Re-extract the full zip — the bundled font files are missing. |

## 9. Files in this package

| File | Purpose |
| --- | --- |
| `GovClaimStudio\` | The application and its runtime (do not edit) |
| `START_GOVCLAIM_STUDIO.bat` | Starts the application and opens the browser |
| `STOP_GOVCLAIM_STUDIO.bat` | Stops only the application |
| `README_WINDOWS_ENGLISH.md` | This guide |
| `BUILD_INFO.txt` | Build date, version and checksums |

---
*GovClaim Studio — Windows portable build (Phase 10).*
*Claims produced are drafts requiring human verification.*
