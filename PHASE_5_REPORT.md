# PHASE 5 — CGHS Rate Matching and Procedure-Only Ward Calculation

**Status:** COMPLETE — reviewed, tested, packaged.
**Branch:** `arena/188bdcde-govclaim-studio` (built on Phase 4, commit `23f9a6b`).
**Date:** 2026-12-11.

> **Production calculations remain DISABLED.** The imported catalogue's
> `base_rate_column` is `null` — the Semi-Private procedure base-rate
> column has not been confirmed. Every calculation surface (engine,
> API, UI) reports `pending_confirmation` with the three catalogue rates
> as reference values only. Nothing in this codebase selects a column
> silently.

---

## 1. Scope delivered

| Area | Delivered |
|---|---|
| `app/rates.py` (new) | Deterministic 11-category classifier, 4-tier catalogue matcher, procedure-only ward engine, save-time mapping validation |
| `app/models.py` | `ClaimDocument.rate_mappings` — human-approved mappings with full history (plain dicts, validated at save) |
| `app/server.py` | `POST /api/rates/match` (stateless), `POST /api/claims/<scheme>/<id>/rates` (approve/reject with server-stamped history; Railway 409), save-time re-validation, scheme guards |
| `app/static/index.html` | CGHS rate-matching review card (analyze, three-rate reference display, candidate/approved labelling, approve/reject with history, ward calculation preview) + Railway pending-status card; draft-review rate status line |
| Tests | `tests/test_rate_matching.py` (22 synthetic, clearly labelled) + `tests/private/test_rate_matching_private.py` (5 real-bill) |

Exclusions honored: no final claim PDF, no ±5% rules, no Fresh/New
Empanelment rules, no automatic rate approval, no automatic duplicate
merging (Phase 4 untouched), no Railway calculations using CGHS data, no
unrelated modules.

## 2. Catalogue (public CGHS data — never modified)

- Source: `data/catalogue/cghs_rates.json`, **1,998 records**, unique
  5-character codes (`LB001`-style, letter prefix + 3 digits), `sr`
  1..1998.
- Every record preserves: `code`, `description`, all three printed rates
  (`rate_non_nabh_raw`, `rate_nabh_raw`, `rate_super_speciality_raw`),
  `speciality`, `source_file`, `source_page`.
- Header: `rate_columns = [rate_non_nabh, rate_nabh,
  rate_super_speciality]`, **`base_rate_column = null`**,
  `ward_multiplier_applied = false`.
- 40 specialities, dominated by Laboratory Investigation (335),
  Oncology Investigations (168), Nephrology/Urology Procedure (161).
- Validation (`app/catalogue.py`) re-checked on every load: unique codes,
  complete fields, all rates numeric, provenance present. Rates are read
  verbatim — never invented, never rewritten.

## 3. Row classification (department-first; keywords alone never a procedure)

Deterministic order — first matching rule wins, output includes
`category`, `confidence` (`confirmed`/`review`), `reasons`,
`department` (verbatim), `payer_group` (verbatim):

1. Pharmacy departments (OP/IP/OT Pharmacy) → refine by dosage-form
   evidence: `Injection` (form=injection), `Medicine` (tablet, capsule,
   syrup, …), else keep the pharmacy department label.
2. Consumable departments → `Cathlab / OT / Ward Consumable`.
3. Services → `Consultation`, `Investigation` (incl. Outsource/Profile),
   `Room Rent`.
4. Procedure departments (name contains "Procedure") → `Procedure` with
   **`confidence: review`** — department evidence only; the reason string
   states confirmation is required before any ward calculation.
5. Known other departments (Equipment, Hospital/Medical services, Package
   charges, Physiotherapy) → `Other Service`.
6. Anything else → `Unclassified / Needs Review` (`review`).

A strong item keyword outside a procedure department never produces the
Procedure category (tested: `COMPLETE BRONCHOSCOPY` under
`Hospital services (others)` → `Other Service`). Uncertain rows stay
visible review candidates.

## 4. Catalogue matching (deterministic tiers, no silent acceptance)

Per procedure row, in order:

1. **exact CGHS code** — `service_code` looked up in the catalogue
   (evidence field + value retained);
2. **verified exact description** — casefold-stripped equality;
3. **normalized description / approved alias** — punctuation/whitespace
   normalization, or an alias established by a previous human approval;
4. **similarity candidates** — difflib ratio ≥ 0.72 → status
   `candidate`, top-3 codes with similarity, warning
   "manual review required; never auto-applied".

Rules enforced by construction:

- `chosen_code` is always `null` in a match — only the approve endpoint
  (a human action) records an approval.
- All three rate columns are carried on every candidate; no column is
  ever chosen, and no highest/lowest rate is picked.
- Conflicting tier results (e.g. code tier says `CN001`, description
  tier says `NS064`) → status `conflict`, ALL candidates preserved,
  visible warning, no rate.
- Unmatched rows → visible warning "no catalogue mapping established;
  no CGHS rate will be assigned".
- The original hospital `description_raw` is never modified.

**Realistic outcome on the five bills:** hospital `service_code` values
are numeric hospital tariff codes (`46221`, `3012400`, …) while catalogue
codes are letter-prefixed (`CC014`) — the two code systems do not
overlap (0 exact-code hits). Descriptions are billed with local names
and reference numbers — 0 exact-description hits. The honest result is
9 similarity candidates and 556 unmatched procedures awaiting human
mapping (§7). This is the designed behavior: nothing is guessed.

## 5. Ward multipliers (procedure-only) and financial integrity

- `WARD_MULTIPLIERS = {general: ×1.10, semi: ×1.00, private: ×1.15}` —
  the only multipliers that exist; no ±5% guideline, no
  Fresh/New Empanelment rules anywhere in the code.
- Applied only when ALL of: category == `Procedure`, mapping approved by
  a human, and a base-rate column explicitly confirmed. For every other
  category the engine returns `not_applicable` with the multiplier
  refused — even with an approved mapping and a confirmed column
  (parameterized test over 13 non-procedure categories).
- Base-rate column: engine parameter + module constant
  `BASE_RATE_COLUMN = None`. Production path never passes a column →
  status `pending_confirmation`, three reference rates shown,
  `ward_adjusted_rate`/`calculated_amount` = `null`. An invalid column
  name raises; nothing falls back to a default.
- Arithmetic: Decimal with integer-paise quantization via `app.money`
  (established half-up policy). Example (synthetic, column explicitly
  confirmed for the engine test only): base ₹350.00 → General ₹385.00,
  Semi-Private ₹350.00, Private ₹402.50; qty 2 amounts and
  billed-vs-calculated differences are paise-exact.
- Kept separate and never overwritten: original hospital qty/rate/amount,
  original portal-pasted text, catalogue base rate, ward-adjusted rate,
  calculated amount, billed-vs-calculated difference. Approvals add their
  own records only (asserted by tests).

## 6. Review interface (existing claim screen)

New CGHS card "CGHS catalogue rate matching (procedures only)" between
duplicate review and draft review:

- **Analyze rates** button (stateless `POST /api/rates/match`), ward tag
  read from the existing ward selector (×1.10/×1.00/×1.15 shown),
  base-rate tag permanently reading "not confirmed — production
  calculation disabled" until the column is confirmed.
- Per-procedure table: hospital description (verbatim) + SL/page/qty/
  billed amount; department/payer; classification with review badge and
  reason tooltip; suggested CGHS code(s) — approved mappings tagged green
  `approved`, candidates tagged blue `candidate` with similarity %;
  catalogue description; the three rates labelled either **"approved
  mapping — reference rates"** or **"candidate reference — NOT
  approved"** (a candidate can never look approved); match method +
  confidence + evidence; warnings; mapping state with history count;
  Approve (candidate dropdown when >1) / Reject actions (enabled only
  after the draft is saved — the server stamps history); ward
  calculation preview (`mapping_required` / `pending_confirmation` with
  selected multiplier, or `calculated` only if a column is ever
  confirmed).
- Draft review shows a rate-matching line (procedures · approved ·
  awaiting mapping · base-rate state).
- Railway page: small status card populated from
  `GET /api/catalogue/railway` — "pending — waiting for a real Railway
  catalogue input; no CGHS data is used".

## 7. Statistics (five real bills, neutral labels)

### 7.1 Classification totals

| Category | BILL_1 | BILL_2 | BILL_3 | BILL_4 | BILL_5 | Total |
|---|---:|---:|---:|---:|---:|---:|
| IP Pharmacy | 438 | 598 | 343 | 503 | 956 | 2,838 |
| Injection | 212 | 253 | 199 | 204 | 421 | 1,289 |
| Investigation | 188 | 198 | 153 | 280 | 423 | 1,242 |
| Procedure (all `review`) | 115 | 70 | 62 | 131 | 187 | 565 |
| Other Service | 41 | 108 | 86 | 78 | 171 | 484 |
| Consultation | 68 | 85 | 60 | 101 | 141 | 455 |
| Medicine | 39 | 71 | 53 | 57 | 71 | 291 |
| Room Rent | 27 | 29 | 23 | 34 | 45 | 158 |
| OT Consumable | 11 | 5 | 3 | 5 | 4 | 28 |
| OT Pharmacy | 5 | 0 | 0 | 0 | 21 | 26 |
| Ward Consumable | 0 | 2 | 2 | 2 | 11 | 17 |
| Cathlab Consumable | 5 | 0 | 0 | 0 | 0 | 5 |
| **Items total** | **1,149** | **1,419** | **984** | **1,395** | **2,451** | **7,398** |

No row fell into `Unclassified / Needs Review` — every extracted
department matched a known rule.

### 7.2 Rate-matching statistics

| Metric | BILL_1 | BILL_2 | BILL_3 | BILL_4 | BILL_5 | Total |
|---|---:|---:|---:|---:|---:|---:|
| Procedures matched | 115 | 70 | 62 | 131 | 187 | 565 |
| Exact code matches | 0 | 0 | 0 | 0 | 0 | 0 |
| Exact description matches | 0 | 0 | 0 | 0 | 0 | 0 |
| Normalized/alias matches | 0 | 0 | 0 | 0 | 0 | 0 |
| **Similarity candidates** | 1 | 2 | 1 | 1 | 4 | **9** |
| **Unmatched** | 114 | 68 | 61 | 130 | 183 | **556** |
| Conflicts | 0 | 0 | 0 | 0 | 0 | 0 |
| Approved mappings | 0 | 0 | 0 | 0 | 0 | 0 |
| Ward-calculated rows | 0 | 0 | 0 | 0 | 0 | 0 |
| Production enabled | no | no | no | no | no | **no** |

### 7.3 Unmatched / ambiguous mapping inventory

**Ambiguous (similarity candidates — manual review required, never
auto-applied): 9 rows**

| Bill | Hospital description (verbatim) | Suggested code | Catalogue description | Similarity |
|---|---|---|---|---:|
| BILL_1 | RYLES TUBE INSERATION CHARGE | CC014 | Ryles Tube Insertion | 0.8333 |
| BILL_2 | LUMBER PUNCTURE (1659088 ) | NS064 | Lumbar Puncture | 0.7368 |
| BILL_2 | RYLES TUBE INSERATION CHARGE | CC014 | Ryles Tube Insertion | 0.8333 |
| BILL_3 | RYLES TUBE INSERATION CHARGE | CC014 | Ryles Tube Insertion | 0.8333 |
| BILL_4 | RYLES TUBE INSERATION CHARGE | CC014 | Ryles Tube Insertion | 0.8333 |
| BILL_5 | URINARY CATHETERIZATION | GP009 | Urinary bladder Catheterisation | 0.8148 |
| BILL_5 | LUMBER PUNCTURE (1682070 ) | NS064 | Lumbar Puncture | 0.7368 |
| BILL_5 | RYLES TUBE INSERATION CHARGE | CC014 | Ryles Tube Insertion | 0.8333 |
| BILL_5 | TRACHEOSTOMY CHANGE | EP092 | Tracheostomy | 0.7742 |

Note the spelling variant "LUMBER" vs catalogue "Lumbar" — exactly the
kind of case that must stay a candidate until a human confirms it.

**Unmatched: 556 procedure rows** (114/68/61/130/183 per bill). These
are hospital procedure rows whose billed names carry local phrasing or
reference numbers with no catalogue twin at any tier — e.g. package-like
names, equipment-day charges, and rows with embedded PMIS references.
They are visibly flagged in the UI, receive no rate, and form the
backlog for the manual mapping workflow. Conflicts: 0 on real bills
(the synthetic conflict case is covered by tests).

### 7.4 What was NOT done (by design)

- No mapping was auto-approved; approved count is 0 until a human acts.
- No ward amount was calculated on any real row (column unconfirmed).
- No rate column was selected; `base_rate_column` remains `null`.

## 8. Tests — exact results

**Full suite: 153 passed / 0 failed / 0 skipped (80.24 s)**
(119 distributable + 34 private; previous phases' 126 tests untouched
and green).

| File | Tests | Result |
|---|---:|---|
| `tests/test_rate_matching.py` (synthetic, clearly labelled) | 22 | 22 passed (1.73 s) |
| `tests/private/test_rate_matching_private.py` (five real bills, neutral labels) | 5 | 5 passed |

Mandated 15-scenario mapping:

| # | Scenario | Test(s) |
|---|---|---|
| 1 | All 1,998 records preserved | `test_all_1998_records_preserved` |
| 2 | Exact code match | `test_exact_code_match` |
| 3 | Exact description match | `test_exact_description_match`, `test_normalized_description_match` |
| 4 | Fuzzy stays candidate | `test_fuzzy_stays_candidate`, `test_fuzzy_candidates_on_real_bills` |
| 5 | Unmatched procedure gets no rate | `test_unmatched_gets_no_rate`, `test_no_rate_without_mapping`, `test_unmatched_inventory_visible` |
| 6 | Conflicting rates flagged | `test_conflicting_matches_flagged` |
| 7 | All three columns preserved | `test_three_rate_columns_preserved` |
| 8 | ×1.10 | `test_ward_multipliers_exact` (general) |
| 9 | ×1.00 | `test_ward_multipliers_exact` (semi) |
| 10 | ×1.15 | `test_ward_multipliers_exact` (private) |
| 11 | Non-procedures never multiplied | `test_non_procedure_never_multiplied` (13 categories), `test_classification_drives_match_scope`, `test_non_procedures_never_receive_rates` |
| 12 | Unconfirmed column blocks production | `test_unconfirmed_column_blocks_production`, `test_api_production_disabled` |
| 13 | Approval history survives save/reopen | `test_approval_history_survives_reopen`, `test_real_bill_approval_flow` |
| 14 | Original hospital + portal amounts unchanged | `test_originals_unchanged`, `test_real_bill_approval_flow` |
| 15 | CGHS/Railway isolation | `test_cghs_railway_isolation` |

Additional coverage: classification taxonomy (22 department/name cases
incl. keyword-alone counter-example), forged-mapping save rejection
(`test_forged_mapping_rejected_at_save`, `test_validate_rate_mappings_unit`),
unknown ward rejection, duplicate-approval 409, per-bill statistics pinned
in `EXPECTED`/`EXPECTED_CLASSES`/`EXPECTED_FUZZY`.

No patient names, dates of birth, addresses, phone numbers, or bill
amounts tied to individuals appear in any distributable test.

## 9. Deliverables

- `PHASE_5_REPORT.md` (this file)
- Updated source: `app/rates.py`, `app/models.py`, `app/server.py`,
  `app/static/index.html`
- `tests/test_rate_matching.py`, `tests/private/test_rate_matching_private.py`
- `GovClaim-Studio-Release-Phase5.zip` + `…zip.sha256`
  (SHA-256 sidecar; patient PDFs and `PROJECT_INPUT_AUDIT.md` excluded)

## 10. Blockers carried forward

1. **Semi-Private base-rate column** (user decision) — production
   calculation stays disabled until explicitly confirmed. The engine is
   ready: one explicit `base_rate_column` assignment flips
   `production_enabled` with no other code change.
2. **Hospital→catalogue crosswalk** — numeric hospital tariff codes and
   letter-prefixed CGHS codes do not overlap; a crosswalk input (or
   continued manual mapping) is needed for systematic exact-code matching.
3. **Railway catalogue** (input) — matcher/status/UI card in place,
   store intentionally empty.
4. **Portal-paste sample** (Phase 3 §5) — unchanged.

## 11. Git history disclosure (carried forward)

The five patient bill PDFs and `PROJECT_INPUT_AUDIT.md` exist in pushed
Git history via merges `56c88a9` and `296f752`. Remediation was reported
in Phase 2.1/3 (forward-only; no history rewrite performed, per
instructions). This phase adds no patient files to the repository.

---

**Phase 5 reported complete. Stopping here — Phase 6 will not begin
without review.**
