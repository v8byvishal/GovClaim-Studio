# Admin PIN & Settings Guide (Phase 9.5)

Covers the **Settings** screen: Admin Mode (PIN-gated actions) and the
letterhead margin settings used by every generated PDF.

---

## 1. Admin Mode — no default PIN

There is **no default PIN**. Nothing like `2580` exists anywhere in the
product; the first operator creates the PIN.

### First-time setup

1. Open **Settings → Admin** card.
2. Enter a new PIN (**4–12 digits**) and confirm it.
3. **Create Admin PIN** stores only a salted **PBKDF2-HMAC-SHA256** hash
   in `data/admin_pin.json` (dev) or the per-user data dir (packaged EXE).
   The PIN itself is never written to disk, logs, or any response.
4. Setup can run **once** — afterwards the PIN can only be *changed*
   (requires the current PIN), never re-seeded or reset to a default.

### Enabling Admin Mode

* **Enable Admin Mode** verifies the PIN and returns a session token.
* The token lives **in memory only** (UI variable + server session map).
  It is never persisted; reloading the page or restarting the server locks
  Admin Mode until the PIN is entered again.
* Sessions auto-lock after **15 minutes of inactivity**
  (`GOVCLAIM_ADMIN_TIMEOUT` seconds overrides; default 900).
* **Lock** ends the session immediately.
* Changing the PIN **invalidates every existing session**.

### What Admin Mode gates

Without an active session, rate-override and local-rate mutations return
`403 {"error": "admin_required"}`:

| Gated action | Route |
|---|---|
| Add / update / approve / revoke rate overrides | `POST /api/rate-overrides/*` |
| Add / update / deactivate–reactivate local rates | `POST /api/local-rates/*` |

Read-only listings and all claim/PDF workflows stay available in normal
mode — Admin Mode only protects *rate configuration*, not patient data.

### API summary

```
GET  /api/admin/status          → {pin_set, default_pin: null, admin_active}
POST /api/admin/setup           {pin, confirm_pin}          (first run only)
POST /api/admin/enable          {pin}                       → {token, timeout_seconds}
POST /api/admin/lock            (X-Admin-Token)
POST /api/admin/pin/change      {current_pin, new_pin, confirm_pin}  (X-Admin-Token)
```

Security properties (asserted by `tests/test_admin_session.py`):
constant-time verify, hash-only storage, wrong PIN → 403, no token
ever returned by `status`, `default_pin` always `null`.

---

## 2. Letterhead margins

Every PDF (CGHS draft/finalize, Railway draft, Railway internal final bill,
letterhead test print) renders inside the configured margins — the top
margin is the **reserved letterhead area** (hospital logo/letterhead
prints there; body content never does).

### Defaults and presets

| Preset | Top | Bottom | Left | Right (mm) |
|---|---|---|---|---|
| **Default (fresh install)** | 14 | 18 | 14 | 14 |
| Standard letterhead | 60 | 20 | 12 | 12 |
| Short letterhead | 45 | *retained* | *retained* | *retained* |
| Plain paper | 15 | *retained* | *retained* | *retained* |

*Standard* is a complete margin set; *Short* and *Plain* change only the
top margin and keep whatever bottom/left/right values are currently
saved (defaults when nothing is saved yet). Manual adjustment after any
preset is always allowed.

### Validation ranges (server-enforced)

* top: **10–150 mm**, bottom: **14–60 mm**, left/right: **5–60 mm**
* top + bottom ≤ **257 mm** (A4 height 297 − printable minimum)

Out-of-range saves are rejected with `400` (`LetterheadError`) — the UI
shows the exact message next to the field.

### Controls

* Four numeric fields with a **live A4 preview** showing the reserved
  letterhead area vs. the printable content area.
* **Save Margin Settings** → `POST /api/settings/letterhead`
* **Test Print Preview** → `GET /api/settings/letterhead/test-pdf`
  (base64 PDF that
  renders sample content inside the current margins — print it to check
  the letterhead alignment on paper)
* **Reset Defaults** → `POST /api/settings/letterhead/reset` (back to 14/18/14/14)

Settings persist in `data/settings.json` (`GOVCLAIM_SETTINGS_PATH`
overrides the path; packaged builds use the per-user data dir).

---

## 3. Environment variables

| Variable | Default (dev) | Purpose |
|---|---|---|
| `GOVCLAIM_ADMIN_PATH` | `data/admin_pin.json` | PIN hash file |
| `GOVCLAIM_ADMIN_PBKDF2_ITERS` | ≥1000 (production value) | PBKDF2 work factor (tests lower it) |
| `GOVCLAIM_ADMIN_TIMEOUT` | `900` | Session idle-lock seconds |
| `GOVCLAIM_SETTINGS_PATH` | `data/settings.json` | Letterhead settings |

`data/*.json` is git-ignored — these files are private runtime state and
never ship in a release ZIP.
