# PHASE 7 — Independent Railway Billing Workflow

**Status:** COMPLETE — reviewed, tested, packaged.
**Branch:** `arena/188bdcde-govclaim-studio` (built on Phase 6, commit `b4980d2`).
**Date:** 2026-12-11.

> **Nothing was invented.** The Phase 0 input audit is unchanged: **no
> Railway catalogue, no Railway bill PDF and no Railway portal sample
> has ever been supplied.** This phase therefore builds only the
> *workflow* — import, validation, matching plumbing, review, storage
> and tests — with clearly-labelled synthetic fixtures. Railway
> production calculations remain **disabled** (`base_rate_column =
> null`), the Railway portal reports `parse_status: awaiting_sample`,
> and **no CGHS rate, code, crosswalk entry or portal mapping is ever
> substituted** for Railway data.

---

## 1. Objective and delivered scope

Phases 1–6 delivered a complete CGHS workflow. Phase 7 gives Railway
its **own, fully separated** claim workflow on the same tested engines
(extraction, duplicates, money, encrypted storage) — re-used, not
duplicated.

| Area | Delivered |
|---|---|
| `app/catalogue.py` | `RailwayRateRecord` (code, description, **original rate columns as imported** — original headers *and* original cell text, speciality, source file/row, `scheme="railway"`) + `RailwayRateCatalogue` reworked: `load_installed()` (missing file → honest `pending_catalogue`, never raises), scheme-marked `save()`, append-only `import_records()` (duplicate codes and non-Railway records refused), `get`/`__iter__`, `status` with `history_count` |
| `app/railway_rates.py` (new) | CSV importer: header parse, explicit/auto **column mapping** (`code` + `description` required — never guessed), row validation, duplicate/conflict detection (intra-file *and* vs. store), preview→commit, history event (source + date + summary), export of validated records |
| `app/rates.py` | `_rates_of()` accepts Railway records (original header dict) alongside CGHS records — match/approve paths never touch CGHS-only columns for Railway |
| `app/server.py` | `AppContext.railway_catalogue` loads the imported file (`GOVCLAIM_RAILWAY_CATALOGUE_PATH` env override for isolated tests); **portal parse scheme guard** (Railway → `awaiting_sample`, CGHS parser never runs on Railway text); `build_claim` railway branches (raw-only portal capture, Railway-only `rate_mappings` validation); `POST /api/catalogue/railway/import` (preview/commit) and `/export`; rates-match railway branch (real analysis once imported, still production-disabled); claim-rates railway branch (409 while pending, `via: crosswalk` refused = 409); save carry-over so a save that omits decision/mapping keys cannot wipe them |
| `app/static/index.html` | Railway portal paste → raw-only awaiting-sample note (client-side heuristic parser **deleted**); CSV rate import with preview table (ok/duplicate/conflict/invalid) → commit → export; "Run match against imported catalogue" panel (original rate columns shown, production note); "Analyze possible duplicates" panel with manual approve/reject/undo; full **`renderRWReview`** (patient · finance · dept items · duplicate decisions · portal raw · catalogue status · mappings · unresolved discrepancies · draft id); `setScheme` + scheme-tagged saved-claim **Open** button (Railway drafts open into the Railway workspace only); Railway save/load state (`rwState`) fully isolated from CGHS `dupState`/`rateState`/`xwState` |
| `app/static/railway_rates_template.csv` (new) | Documented import template; the example row has a **blank code** so importing the template applies **0 records** (test-verified) |
| `.gitignore` | `data/catalogue/railway_rates.json` (runtime import artifact — never committed) |

## 2. Input inspection (Phase 0 audit, re-verified this phase)

| Input | Status | Consequence |
|---|---|---|
| Railway rate catalogue | **ABSENT** (only `data/catalogue/cghs_rates.json` exists) | Store stays `pending_catalogue`; matching + production disabled until a real import; template documented; CGHS data never substituted |
| Railway bill PDFs | **ABSENT** (5 CGHS bills only) | Extraction tests use a clearly-labelled synthetic 1-page PDF; no Railway bill format is assumed |
| Railway portal sample | **ABSENT** | `parse_status/mapping_status: awaiting_sample`; raw text kept byte-exact; no field parser written; CGHS mappings never applied |
| XLSX support | **Not possible** (deps: `pdfplumber`, `cryptography` only) | Import is **CSV-only**; XLSX/PDF rate lists documented as unsupported |

## 3. Railway catalogue importer

* **Two-step**: preview (nothing stored) → commit (clean rows only).
* Column mapping: `code`/`description` auto-detected or explicitly
  mapped; **every other column is preserved verbatim** with its
  original header and original cell text (`"1,200.00"` stays
  `"1,200.00"`). `base_rate_column` is never selected — stays `None`.
* Row outcomes: `ok`, `duplicate` (identical content — skipped),
  `conflict` (same code, different content — **reported, never
  imported, never auto-chosen**, existing store record preserved),
  `invalid` (missing code/description or non-numeric rate cell).
* Provenance: source filename + timestamp recorded in catalogue
  history; export returns validated records with original columns.
* After import: `status: imported`, `ward_multiplier_applied: false`,
  note that the base-rate structure is unconfirmed → production stays
  disabled.

## 4. Railway portal (completely separate from CGHS)

* Save stores `portal_raw` **byte-exact** with
  `scheme="railway"`, `parse_status="awaiting_sample"`,
  `mapping_status="awaiting_sample"`; `fields`/`rows` empty.
* `/api/portal/parse` with `scheme: "railway"` returns the awaiting-
  sample envelope (`raw_chars`, note) and **never invokes the CGHS
  parser**; unknown schemes → 400.
* The former client-side heuristic parser for Railway was **removed
  entirely** (`parsePortalText` no longer exists).

## 5. Procedure matching + ward rules

* Matching runs **only** against the imported Railway catalogue
  (`scheme: railway` echoed; `catalogue.scheme == "railway"`;
  record count = imported fixtures, never 1,998). A CGHS description
  (`Ryles Tube Insertion`, code `3012400`) under the Railway catalogue
  is `unmatched` with **zero candidates**, and a forged `CC014`
  mapping cannot validate (400) — no CGHS crosswalk entry can become a
  Railway mapping.
* Tiers reuse the Phase 5 engine (exact code → exact description →
  normalized/alias → similarity ≥ 0.72); approvals are per-item,
  manual, candidate-gated, with revision history inside the encrypted
  Railway claim.
* Ward selection: General ×1.10 / Semi-Private ×1.00 / Private ×1.15
  (`WARD_MULTIPLIERS`, Decimal) shown as labels only; non-procedure
  rows **never enter the rate surface** (no multiplier can touch
  medicines/injections/consumables/investigations/consultations/room
  rent) and no row is ever `calculated` while `base_rate_column` is
  `None`.

## 6. Railway review interface + scheme isolation

`renderRWReview` (Railway page only) shows: patient/admission grid ·
financial summary (originals) · all department line items · duplicate
decisions · portal raw info · rate catalogue status · approved
mappings · unresolved discrepancies (extraction warnings, pending
catalogue, missing mappings, awaiting portal sample) · draft id/save
time. Scheme selection is explicit (`setScheme`, scheme-tagged Open
buttons, nav wiring); `rwState` never reads or writes
`dupState`/`rateState`/`xwState`, and CGHS screens are untouched by
Railway actions (test-verified).

## 7. Tests — exact results

* **New:** `tests/test_railway_workflow.py` → **16 passed (0.74 s)**
  — all synthetic, clearly labelled; no patient data; isolated
  catalogue via `GOVCLAIM_RAILWAY_CATALOGUE_PATH`.
* **Full suite: 193 passed / 0 failed / 0 errors (169.5 s)** —
  177 Phase 1–6 baseline + 16 new; run twice green (172.7 s / 169.5 s).
* Static smoke: `/static/railway_rates_template.csv` → 200; index.html
  contains `rwImportBtn`/`rwMatchBtn`/`rwDupBtn`/`rwReviewView`/
  `rwMatchView`/awaiting-sample banner/template link; all 4 inline
  scripts `node --check` OK; `/api/health` reports both catalogues
  separately (`railway_catalogue.status = pending_catalogue` on a fresh
  workspace).

## 8. Railway workflow coverage (14 mandated scenarios)

| # | Scenario | Test | Result |
|---|---|---|---|
| 1 | Railway claim creation/saving | `test_railway_claim_creation_and_saving` | PASS |
| 2 | Railway PDF extraction (synthetic PDF, labelled) | `test_railway_pdf_extraction_synthetic` | PASS |
| 3 | Patient + financial field preservation | `test_patient_and_financial_fields_preserved` | PASS |
| 4 | Department line-item reconciliation | `test_department_line_items_reconciled` | PASS |
| 5 | Duplicate approve / reject / undo (originals + history kept) | `test_duplicate_approve_reject_undo` | PASS |
| 6 | Portal raw-text preservation (`awaiting_sample`) | `test_portal_raw_text_preserved_awaiting_sample` | PASS |
| 7 | Catalogue import + validation (preview→commit, provenance) | `test_catalogue_import_preview_and_validation` | PASS |
| 8 | Duplicate/conflicting rate records (never auto-resolved) | `test_duplicate_and_conflicting_rate_records` | PASS |
| 9 | Matching cannot read the CGHS catalogue | `test_matching_never_reads_cghs_catalogue` | PASS |
| 10 | CGHS/Railway draft isolation | `test_cghs_railway_draft_isolation` | PASS |
| 11 | Decimal money precision (paise, printed form) | `test_decimal_money_precision_preserved` | PASS |
| 12 | Ward multipliers never on non-procedures | `test_ward_multipliers_procedures_only` | PASS |
| 13 | Pending catalogue blocks production calculations | `test_pending_catalogue_blocks_production` | PASS |
| 14 | Save/reopen preserves Railway decisions | `test_save_reopen_preserves_railway_decisions` | PASS |
| + | Import template harmless (0 records fabricated) | `test_railway_template_is_harmless_and_documented` | PASS |
| + | Shared-endpoint scheme guards | `test_shared_endpoint_scheme_guards` | PASS |

**Sample honesty:** scenarios 2, 5, 7–12, 14 use synthetic fixtures
(`SYNTHETIC_*` labels, fixture codes `RW0xx`/`RW1xx`, fixture rates)
because **no real Railway input exists**. They prove plumbing and
safeguards only — fixture rates are never presented as Railway tariffs
and never feed a production calculation.

## 9. Railway workflow coverage vs. remaining missing inputs

| Workflow step | Buildable now? | Blocked on |
|---|---|---|
| Create/save/reopen Railway drafts, encrypted scheme-separated storage | ✅ | — |
| Hospital PDF extraction into Railway claim | ✅ (generic engine; real Railway bills not available) | A real Railway bill PDF to validate format assumptions |
| Financial summary + discrepancy warnings | ✅ | — |
| Department line-item review tables | ✅ | — |
| Duplicate detection + manual approve/reject/undo | ✅ | — |
| Portal raw capture | ✅ | **Railway portal sample** → field mappings (`awaiting_sample`) |
| Catalogue CSV import/export + validation | ✅ | — |
| Procedure matching + manual mapping decisions | ✅ (plumbing) | **Real Railway catalogue** to produce meaningful candidates |
| Ward multiplier labels (1.10/1.00/1.15) | ✅ | — |
| **Production rate calculation** | ❌ disabled by design | **Railway base-rate structure** (which column is the Semi-Private base?) **and** the real catalogue |
| Final claim PDF | ❌ excluded (Phase scope) | PDF template (carried blocker) |

**Missing-input list (unchanged + Railway):** ① Railway rate
catalogue (input — confirmed absent), ② Railway portal sample
(input — confirmed absent), ③ Railway bill PDF(s) (input — confirmed
absent), ④ Semi-Private base-rate column confirmation (user),
⑤ portal-paste CGHS sample (Phase 3 §5), ⑥ final PDF template.

## 10. Financial / security posture (verified)

* Money: `Decimal`/paise everywhere (`money_str` printed form,
  `parse_money` on save; test round-trips ₹1,000,000,000.99 exactly).
* AES-256-GCM claim storage; scheme-separated directories + keys
  (unchanged Phase 1 design, re-verified by isolation test).
* Localhost binding only; extraction stays memory-only (no plaintext
  PDF temp files); no PowerShell/hidden execution anywhere.
* Financial discrepancies surface as warnings — never auto-resolved.

## 11. Deliverables

* `PHASE_7_REPORT.md` (this file)
* Updated application source (`app/catalogue.py`, `app/railway_rates.py`,
  `app/rates.py`, `app/server.py`, `app/static/index.html`,
  `.gitignore`)
* `app/static/railway_rates_template.csv` (import template)
* `tests/test_railway_workflow.py` (16 tests, exact results §7)
* Railway workflow coverage + missing-input report (§8–§9)
* Phase 7 backup ZIP + SHA-256 sidecar:
  `GovClaim-Studio-Release-Phase7.zip` — **51 entries / 2,046,089
  bytes**, SHA-256
  `a05ffc6e05916c101b73cce6d77a6f7f460d86cae21a2cd9400e3d905ea6c216`
  (sidecar committed; ZIP itself gitignored per repo policy; Phase 6
  manifest ⊆ Phase 7 +4 new files; forbidden-content scan clean — no
  patient PDFs, no `PROJECT_INPUT_AUDIT.md`, no runtime
  `railway_rates.json`)

## 12. Git history disclosure (carried forward)

The 5 patient PDFs and `PROJECT_INPUT_AUDIT.md` exist in **pushed**
history via merges `56c88a9` and `296f752`. Git history is
**forward-only** — no rewrite will be performed. Those files remain
untracked/gitignored, are excluded from every ZIP, and no
patient-identifying data appears in this report or in distributable
tests (neutral `BILL_1..BILL_5` / `SYNTHETIC_*` labels only).

## 13. Blockers carried forward

1. **Semi-Private base-rate column** (user confirmation) — production
   calculation stays disabled for both schemes.
2. **Railway catalogue** (input) — matching has no real data; only
   synthetic fixtures prove plumbing.
3. **Railway portal sample** (input) — field mappings remain
   `awaiting_sample`.
4. **Railway bill PDF(s)** (input) — extraction format validated only
   against a synthetic page.
5. Portal-paste CGHS sample (Phase 3 §5); final claim PDF template.

---

**Phase 7 complete. Stopping here for review — Phase 8 will not start
without explicit approval.**
