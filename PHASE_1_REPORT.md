# GovClaim Studio — Phase 1 Report

Date: 2026-12-11 · Branch: `arena/333b7b31-govclaim-studio` · Status: **complete — 44/44 tests passing**

Phase 1 built the application foundation only. No PDF extraction, duplicate matching, rate calculation, or final PDF generation was implemented.

---

## 1. Updated source files

```
PROJECT_INPUT_AUDIT.md                     Phase 0 audit — kept, unchanged
GovClaim_Studio_Dual_Scheme_UI_Starter.html ORIGINAL starter — kept byte-identical (SHA-256 verified by tests)
app/
  __init__.py                              package marker
  money.py                                 Decimal / integer-paise money (strict parsing, no floats)
  models.py                                scheme-separated data models + evidence/discrepancy types
  catalogue.py                             CGHS loader (validated, 1998 records) + Railway store (pending)
  storage.py                               local JSON claim store, one directory per scheme
  server.py                                stdlib HTTP server: static UI + JSON API
  static/index.html                        working copy of the starter with Phase 1 fixes
tools/
  import_cghs_catalogue.py                 read-only PDF → JSON importer (re-runnable)
data/
  catalogue/cghs_rates.json                1,998 records, all three rate columns, provenance
  claims/                                  runtime draft storage (scheme-separated, git-kept empty)
tests/                                     7 focused test files + input manifest
requirements.txt / requirements-dev.txt    pdfplumber (import tool), pytest (tests)
.gitignore                                 excludes .venv, caches, runtime claims, ZIPs
PHASE_1_REPORT.md                          this document
```

Run (Windows): `py -m venv .venv` → `.venv\Scripts\pip install -r requirements-dev.txt` → `.venv\Scripts\python -m app.server` → open `http://localhost:8765/`.
Run (POSIX): `.venv/bin/pip install -r requirements-dev.txt` → `.venv/bin/python -m app.server`.

## 2. UI integration (original file untouched)

Fixes live only in `app/static/index.html` (working copy; tests prove the original's hash is unchanged):

- **Dual-active bug fixed** — `#page-railway` no longer loads with `class="page active"`; exactly one screen (`page-cghs`) is active on load. Regression-tested.
- **Navigation** between all four screens (CGHS Billing, Railway Billing, Saved Bills, Settings) verified working, including breadcrumb and the "＋ New CGHS claim" jump.
- **Generate Claim / Generate final PDF** remain `disabled` on both schemes — no simulation, no enabling logic anywhere.
- **Save is real, not a placeholder** — "Save draft"/"Save claim" now POST to the local data service and show the actual server result (success with claim id, or the real error). The old "saving will be connected…" toasts were removed (test-enforced).
- **Saved Bills** now lists actually saved drafts per scheme (with scheme tags, id, timestamp, status); the sidebar record count updates from the server.
- **Status chip** performs a live `/api/health` check ("Local data service · online/degraded/offline").
- All other audited controls, screens, ward notes (×1.10/×1.00/×1.15, procedures only), department tabs, duplicate-review panel, preview modal and settings remain present and unchanged in behaviour.

## 3. Data foundation

Scheme-separated models (`app/models.py`), all money as `Decimal` quantised to paise (`app.money`):

- `PatientAdmissionDetails` (incl. printed `age_raw`, `doa_raw`, relation label/value, per-field `Evidence`)
- `HospitalBillInfo` (bill number/date, document type, page count, department order, payer code)
- `DepartmentLineItem` (raw + parsed qty/rate/amount, HSN, PMIS, alias cell, payer vs patient section, source page)
- `FinancialSummary` (printed values, raw label→string map, paise-exact `exact_department_sum`, `discrepancies` list — printed values are never corrected)
- `PortalClaimPaste` (verbatim `raw_text`, parse status)
- `RateCatalogueRecord` (three raw rate columns + provenance, no base field)
- `DuplicateReviewDecision` (identity keys incl. strength/form/unit/payer group, pending/approved/rejected)
- `ReconciliationResult` (four totals, status, discrepancies)
- `ClaimDocument` + `CGHSClaim` / `RailwayClaim` (factory `new_claim()`; scheme enforced on class and on storage)

Storage: `data/claims/<scheme>/<claim_id>.json`, cross-scheme load/save rejected.

## 4. CGHS catalogue handling

- Imported **all 1,998 audited records** from the original PDF (read-only) into `data/catalogue/cghs_rates.json`.
- **All three columns kept**: `rate_non_nabh_raw`, `rate_nabh_raw`, `rate_super_speciality_raw` (raw printed strings + Decimal properties).
- **`base_rate_column = None`** — no Semi-Private base column selected; **no ward multiplier or rate calculation anywhere** (`ward_multiplier_applied: false` is asserted by tests).
- The ±5 % front-matter guideline and Fresh Empanelment rules were **not** implemented.
- Validation on load: count = 1998, unique codes, Sr 1…1998, all rates numeric, provenance present.

## 5. Railway foundation

- `RailwayClaim` model + `data/claims/railway/` namespace + Railway screen wiring exist as a separate workflow.
- `RailwayRateCatalogue` is empty with status `pending_catalogue`; importing any record not marked `scheme='railway'` **raises** (tested with CGHS-shaped data).
- No CGHS rate is copied into Railway; no Railway rate was invented.

## 6. Tests — exact command and results

Command: `.venv/bin/python -m pytest tests/ -v` (Python 3.11.2, pytest 9.2.0)

```
============================= test session starts =============================
collected 44 items

tests/test_catalogue.py (9)      — file exists, count 1998, unique codes/sr,
                                   three columns kept, no base column/multiplier,
                                   provenance, verbatim rate strings,
                                   railway pending, malformed catalogue rejected
tests/test_models.py    (4)      — full CGHS claim creation, independent Railway
                                   claim, money+discrepancy round-trip,
                                   scheme-separated storage + guards
tests/test_money.py     (7)      — printed-value parsing, malformed rejected,
                                   paise round-trip, exact arithmetic
                                   (12 dept amounts = 1,551,852.53 ≠ printed
                                   1,551,853.00, difference preserved),
                                   half-up quantise, bill-format strings,
                                   sub-paise rejected
tests/test_navigation.py(7)      — 4 screens, single active page (regression),
                                   nav buttons/wiring, Generate disabled ×2,
                                   no placeholder save toasts, ward-note language
tests/test_preservation.py(7)    — manifest coverage, all 9 originals unmodified
                                   (SHA-256), working copy ≠ original,
                                   audit doc kept, catalogue raws verbatim,
                                   portal raw text verbatim, line-item raws kept
tests/test_screen_separation.py(6) — distinct scheme sections, rw* control pairs,
                                   scheme-scoped ward/dept selectors, factory
                                   classes, Railway store refuses CGHS data,
                                   separate store objects
tests/test_startup.py   (4)      — server starts and serves UI, /api/health
                                   (1998 / base null / railway pending),
                                   catalogue endpoints, real save+list+cleanup
                                   round-trip with scheme isolation

============================== 44 passed in 0.62s =============================
```

**Result: 44 passed, 0 failed.** (First run: 42 passed, 2 failed — both were test-code defects, fixed; no product behaviour was weakened.)

Live startup verification (server running on port 8765): `GET /` → 200, `GET /api/health` → `{"status":"ok","phase":1,…}`, `POST /api/claims` → 201 with claim id, `GET /api/claims?scheme=railway` → lists only Railway claims (smoke-test artifact removed afterwards).

## 7. Remaining blockers

1. **Semi-Private base-rate column decision (user)** — Non-NABH / NABH / Super-Speciality must be confirmed before any rate lookup, ward multiplier (×1.10/×1.00/×1.15) or calculation is implemented.
2. **Railway rate catalogue (input)** — required before Railway rate import; store stays `pending_catalogue`.
3. **CGHS portal paste sample (input)** — needed to validate the portal parser (not in Phase 1 scope).
4. **"Identified procedures" rule (decision)** — crosswalk strategy between hospital codes (`2117`, `N002-2025`) and catalogue codes (`CN002`).
5. **Final claim PDF template (input)** — required before the generation phase.
6. Next-phase scope explicitly not started: PDF extraction, duplicate matching, rate calculations, final PDF generation.

## 8. ZIP backup

`GovClaim-Studio-Phase1.zip` (workspace snapshot: originals, app, data/catalogue, tests, tools, docs; excludes `.git`, `.venv`, caches, runtime claims).
