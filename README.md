# GovClaim-Studio

Hospital claim preparation for **CGHS** and **Railway** schemes: upload a
hospital bill PDF, review the extracted patient / bill / department data,
apply reviewed corrections and approvals, and generate clearly-labelled
internal draft PDFs. Everything runs locally — claims are stored encrypted
(AES-256-GCM) under `data/claims/`, and no data leaves the machine.

> **Honesty rules baked into the product:** every generated PDF is marked
> DRAFT; the Railway final bill is labelled
> `FINAL — INTERNAL RAILWAY CONSOLIDATED BILL` with
> `official_format: false`; no rate, code or portal value is ever invented —
> missing values are shown as missing.

## Features

* **CGHS workflow** — hospital PDF extraction → portal paste (optional,
  evidence-backed parse) → corrections → duplicate review (exact-identity
  merges only) → rate matching against the shipped CGHS catalogue →
  crosswalk import audit → draft / finalize-check PDFs.
* **Railway workflow (Phase 9.5, Section D)** — 4-step flow built only on
  the hospital PDF: Hospital Bill → Department Review → Codes &
  Corrections → Final Bill. **No portal paste exists in this flow**;
  approved row corrections, safe voids (row kept as evidence), approved
  duplicate merges and approved custom/manual codes feed the internal
  consolidated bill. See `RAILWAY_WORKFLOW_GUIDE.md`.
* **Settings screen (Phase 9.5)** — Admin PIN (no default PIN), letterhead
  margins with presets and live A4 preview, master rate overrides and
  local rates. See `ADMIN_AND_SETTINGS_GUIDE.md` and
  `RATE_OVERRIDES_GUIDE.md`.
* **Scheme isolation** — CGHS rates, portal data and crosswalk imports can
  never enter the Railway scheme, and vice versa; cross-scheme reads 404.

## Running

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip install -r requirements.txt
.venv/bin/python -m app.server                   # serves the UI (default port in app.settings)
```

Open the printed local URL. The UI is a single page
(`app/static/index.html`) driving the same HTTP API the tests use.

## Tests

```bash
.venv/bin/python -m pytest tests -q
```

Distributable suite only — `tests/private/` needs the five original patient
bill PDFs and `PROJECT_INPUT_AUDIT.md` (never distributed) and skips
cleanly when they are absent.

## Documentation

| Document | Contents |
|---|---|
| `ADMIN_AND_SETTINGS_GUIDE.md` | Admin PIN setup/session/lock + letterhead margin settings |
| `RATE_OVERRIDES_GUIDE.md` | Master rate overrides (approved only) + local rates books |
| `RAILWAY_WORKFLOW_GUIDE.md` | Railway 4-step workflow, corrections/voids/merges, internal final bill |
| `PHASE_1_REPORT.md` … `PHASE_9_5_REPORT.md` | Per-phase implementation reports and release-package hashes |

## Runtime state files (never committed)

`data/*.json` is ignored by git: `admin_pin.json` (PBKDF2 hash only),
`settings.json` (letterhead), `rate_overrides.json`, `local_rates.json`,
`railway_custom_codes.json`. Paths can be overridden with the
`GOVCLAIM_*_PATH` environment variables documented in the guides.
