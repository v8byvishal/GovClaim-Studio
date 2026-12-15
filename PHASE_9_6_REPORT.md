# PHASE 9.6 REPORT — Multi-Hospital Extraction + Standard Government Bill

ZIP: `GovClaim-Studio-Release-Phase9.6.zip` — **119 entries,
3,200,935 bytes**. ZIP SHA-256:
`c701509bb2892dd6844ec1c400e6d5c2456daacd8640d4219648b49f84cc9542`
(sidecar `GovClaim-Studio-Release-Phase9.6.zip.sha256` committed
alongside; the copy of this report inside the ZIP carries the
`PENDING-SHA256` placeholder — Phase 8/9 packaging precedent)

**Branch:** `arena/fc407af1-govclaim-studio` (continues from Phase 9.5, commit `9ef5774`)
**Date:** 2026-12-11
**Scope:** Sections 1–5 and E–L of the Phase 9.6 specification. Phase 10 (Windows
packaging/EXE) was **not** started, per the completion rule.

---

## 1. Test results (honest counts)

| Category | Count |
|---|---|
| **Passed** | **300** |
| **Failed** | **0** |
| **Skipped** (inputs absent — NOT passed) | **49** |
| Unexecuted | 0 |

- Full suite run once after focused development and one confirmed fix:
  `300 passed, 49 skipped in 35.40 s`.
- Phase 9.5 baseline was 220 passed / 49 skipped → **+80 new Phase 9.6 tests**,
  zero regressions (no existing test was weakened or skipped).
- **Skipped ≠ passed.** All 49 skips are `tests/private/*` tests whose real
  source inputs are absent from this environment (the five Apollo PDFs
  `35394.pdf, 39538(1).pdf, 43252.pdf, 43514.pdf, 44061.pdf` and
  `PROJECT_INPUT_AUDIT.md`). Skip breakdown:
  extraction 14 · duplicates 7 · integration_cghs 6 · crosswalk 5 ·
  rate_matching 5 · claim_pdf 5 · finance_values 4 · preservation 2 ·
  extract_api 1 = 49.
- **Not performed / not claimed:** browser verification (automation
  unavailable — UI covered by static asserts only), Windows verification,
  validation against any non-Apollo hospital (no such bills exist here).

### New Phase 9.6 test files (80 tests)

| File | Tests | Covers |
|---|---|---|
| `tests/test_universal_patient_fields.py` | 9 | 11-field schema, layouts A/B/C, relation-block exclusion, alternatives, IP==UHID guard, multi-page synthetic fixture |
| `tests/test_format_profiles.py` | 9 | layout signature (labels only), propose→pending→approve lifecycle, rejected-terminal, patient-key rejection, general-path fallback |
| `tests/test_extraction_config.py` | 8 | typed v1 config, safety floors cannot be weakened, corrupt/unknown-version fallback, alias override |
| `tests/test_ocr_fallback.py` | 7 | text mode never OCRs, injected local OCR, engine-missing → honest `ocr_unavailable`, disabled → `ocr_disabled`, local-only status |
| `tests/test_standard_bill.py` | 12 | Sections A–E, DOA≠DOD/bill-date independence, blanks never fabricated, paise-exact sums, printed-vs-computed discrepancy recorded, corrections audit |
| `tests/test_patient_corrections_api.py` | 10 | correction lifecycle + undo via HTTP, reason required, extraction never overwritten, standard-bill JSON/PDF endpoints, profile propose/approve/reject endpoints |
| `tests/test_ui_static96.py` | 8 | BPL inputs, standard-bill buttons, source-details panels, PRIMARY96 (11 pairs), dept search, palette tokens, 4-nav pin, script-block syntax |
| `tests/test_acceptance_phase96.py` | 17 | the 17 acceptance checks (A01–A17), incl. Railway portal isolation, scheme isolation, security posture, PDF "Page X of Y", Apollo-skip honesty |

---

## 2. What was built

### Sections 1–5 — extraction
- **`app/extraction/schema.py`** — exactly 11 primary fields in fixed order
  (`patient_name, age, sex, bill_number, bpl, ip_number, uhid, doctor, doa,
  dod, bill_date`). Label/alias line scan + merge with the Apollo-verified
  header walk. Rules enforced at merge: bill date never substituted from DOD;
  DOA/DOD kept separate with their own date/time parts; IP≠UHID (identical
  values flagged for review, never merged); relation labels (Father/Guardian/
  Spouse/Attendant) block patient-name collection; competing values kept as
  `alternatives`; blanks return explicit missing records (review=True) —
  never fabricated; raw + normalized both retained.
- **`app/extraction/config.py`** — centralized typed versioned config
  (`CONFIG_VERSION=1`, 9 dataclasses, `load_config()` → `(cfg, warnings)`,
  never raises). Safety floors: tolerance_paise=0, exact_identity_only=True,
  min_shared_tokens≥3, local engine `tesseract|none`.
- **`app/extraction/format_detect.py`** — text vs scanned detection
  (selectable-text threshold), dynamic header/footer repeat detection,
  `detect_hospital()` from **document furniture → page-1 title → filename
  only** (source always `document_layout_only`; patient values are never an
  input), `layout_signature()` = sha1 of labels + hospital slug (patient
  values excluded), `analyze_document()` → `profile|general` + unfamiliar flag.
- **`app/extraction/profiles.py`** — approved-only profile store
  (`data/hospital_profiles.json`, env-overridable): propose → **pending** →
  explicit approve → reusable; reject is terminal (confirmed defect fixed —
  see §4); patient-identifying keys rejected from `field_aliases`.
- **`app/extraction/ocr.py`** — layered strategy: reliable text pages are
  never OCR'd; unreliable pages use the **local** engine only;
  `engine_status()` exposes local binaries and states "no cloud OCR";
  missing engine → `ocr_unavailable` warning + blank-for-review, never a
  silent pass. `ensure_readable()` returns
  `pages_scanned, unreliable_pages, ocr_attempted, ocr_succeeded, ocr_engine,
  ocr_available, text_threshold, texts`.
- **`app/extraction/__init__.py`** — `extract_bill` wiring: config →
  `ensure_readable` → header walk → `extract_primary_fields` → page-1 OCR
  layer → hospital/signature/profile/analyze; result keys `primary` +
  `format`; stats `format_path, format_unfamiliar, hospital_detected,
  text_mode, ocr_pages, primary_found, primary_missing`.
- Department/finance extraction untouched in behaviour (verified by the
  synthetic two-page fixture: 3 line items, 2 departments survive).

### Sections E–G — corrections, profiles, standard bill
- **Corrections API** — `POST /api/claims/<scheme>/<id>/corrections/patient`
  (11-field whitelist, non-empty value **and reason**, evidence block,
  originals never touched) and `POST .../corrections/undo` (marks latest
  active correction `reversed=True`; history retained).
- **Profiles API** — `GET /api/formats/profiles`,
  `POST /api/formats/profiles/{propose,approve,reject}`.
- **`app/standard_bill.py`** — `build_standard_bill()` renders Sections A–E:
  A = only the 11 primary fields (effective values; `corrected` /
  `original_value`); B = hospital + document info separately; C = claim line
  items grouped by department (extraction fallback, nothing dropped);
  D = printed originals + paise-exact computed totals + discrepancies
  **recorded, never adjusted**; E = audit trail (corrections, railway
  corrections/voids/manual items) with reason/user/time.
  `official_format: False` + honesty notice (it is not a government template).

### Sections G/I — PDF, config, UX
- **`app/pdfgen.py`** — `_render_standard_bill` + `build_standard_bill_pdf`
  (two-pass Page X of Y, letterhead margins from settings, standard-bill
  footer banner). API smoke: 2 pages, ~53 KB, min word top within margins.
- **`app/server.py`** — routes: GET `.../standard-bill` (JSON, wrapped
  `{bill: …}`), GET `.../pdf/standard` (base64 PDF), corrections + profiles
  handlers.
- **`app/static/index.html`** — BPL inputs (`bplStatus`, `rwBplStatus`),
  `evOf` primary-schema fallback, FIELDS `bpl` entry, Preview Standard Bill
  buttons (`previewStdBill`, `rwPreviewStdBill`), View Source Details
  buttons + hidden panels showing the 11-field evidence and an explicit
  "not extracted" honesty line for address/phone/attendant fields, dept
  search inputs (`deptSearch`, `rwDeptSearch`), palette tokens
  Ice Silver `#DDE3E8` / Deep Aubergine `#3A0F34` / Marigold `#EAAA00`.
  **4-nav structure unchanged** (pinned by `test_navigation.py`).
  All 6 inline script blocks parse (`new Function` check).
- **`app/models.py`** — `PatientAdmissionDetails.bpl` added.

---

## 3. Acceptance mapping (17/17 in `test_acceptance_phase96.py`)

| # | Acceptance item | Result |
|---|---|---|
| A01 | Exactly 11 primary fields | pass |
| A02 | No address/phone/attendant fields (schema + Section A) | pass |
| A03 | DOA≠DOD; bill date independent of DOD | pass |
| A04 | IP≠UHID; identical values flagged | pass |
| A05 | Blanks never fabricated (all 11 present, review=True) | pass |
| A06 | Standard bill Sections A–E + honesty notice | pass |
| A07 | Reconciliation independent; printed never adjusted | pass |
| A08 | Correction reason required; reversible | pass |
| A09 | Originals never overwritten (extraction + claim + Section E) | pass |
| A10 | Profile pending not reusable until approved | pass |
| A11 | Hospital identity from layout only | pass |
| A12 | Offline OCR only; no cloud endpoints anywhere | pass |
| A13 | Railway never stores portal paste (API-checked) | pass |
| A14 | Scheme isolation (cross-scheme access 404; class scheme fixed) | pass |
| A15 | Security posture (localhost bind, `default_pin: null`) | pass |
| A16 | Standard bill PDF renders with "Page X of Y" | pass |
| A17 | Apollo real-source tests skipped, not passed | pass |

---

## 4. Defects found and fixed (focused-first, confirmed only)

1. **`approve_profile` accepted a rejected profile** (reject → approve →
   reusable), violating approved-only/human-verified discipline. Fixed in
   `app/extraction/profiles.py`: rejected is terminal — approval raises
   `ProfileError` and a fresh verified proposal is required. Covered by
   `test_format_profiles.py` + `test_patient_corrections_api.py`.

No other production defect surfaced during focused testing; test-side issues
(response shapes, dataclass field names) were corrected in the tests
themselves.

---

## 5. API verification performed (localhost, synthetic payloads)

- Save claim (201) → `GET .../standard-bill` (200, all 11 Section A fields)
  → `GET .../pdf/standard` (200, `%PDF`, 2 pages, `official_format: False`).
- Correction 201 (original kept in extraction snapshot) → 400 without
  reason → undo 200 → effective value restored, `reversed: True` retained.
- Profiles propose 201 → approve 200 → list 200; reject 200 → approve 400.
- Railway save with `portal_raw` → `portal_paste: None`; standard bill
  contains no portal content.
- Admin status: `default_pin: null`; server binds `127.0.0.1`.

---

## 6. Limitations & blockers (unchanged)

- Five Apollo source PDFs absent → real-source regressions skip honestly
  (never reported as passed). **No validation against other hospitals is
  claimed** — only Apollo bills ever existed for this project, and they are
  not in this environment.
- No local OCR engine (`tesseract` not installed) → engine reported
  unavailable; scanned pages flag for manual review.
- Browser automation unavailable → UI verified statically only; no browser
  claim is made.
- Base-rate column, Railway catalogue/samples, official Railway template
  remain external blockers from earlier phases.
- No cloud OCR is used or configurable anywhere.

---

## 7. Deliverables

- Code: `app/extraction/{config,schema,format_detect,profiles,ocr}.py`,
  `app/standard_bill.py`, wiring in `app/extraction/{__init__,models}.py`,
  `app/{models,server,pdfgen}.py`, `app/static/index.html`.
- Tests: 8 files, 80 tests (flat in `tests/`); full suite
  **300 passed / 49 skipped / 0 failed**.
- This report: `PHASE_9_6_REPORT.md`.
- Release: `GovClaim-Studio-Release-Phase9.6.zip` + `.sha256` sidecar
  (no keys, no PII, no runtime claim data; sidecar excluded from the
  archive itself).

**Phase 10 not started** — awaiting review and approval of this report and
the ZIP.
