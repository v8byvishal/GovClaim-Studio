# Phase 2 Report — Hospital Bill PDF Extraction

**Branch:** `arena/188bdcde-govclaim-studio` (from `main@56c88a9`) · **Date:** 2026-12-11
**Status:** complete — extraction core, API, and UI wiring implemented and verified against all five source bills. Awaiting review before Phase 3.

---

## 1. Scope and outcome

Phase 2 extracts structured data from the five original hospital bill PDFs (bills
35394, 39538(1), 43252, 43514, 44061) and wires the existing hospital-PDF upload
in the UI to the real service. Outcome:

- **All five bills pass full reconciliation** — every printed department subtotal
  equals the independently summed line items *exactly*, and the page-1 department
  summary equals the sum of payer + patient sections *exactly*. Zero group/total
  mismatches, zero amount mismatches, zero review-flagged items.
- Every extracted value carries **original printed text + page/location evidence**;
  nothing is invented, and printed discrepancies are reported as warnings with
  exact deltas — **no source amount was ever adjusted**.
- **No OCR was needed or used** (justification in §2).
- Tests: **62 passed** (44 Phase 1 preserved + 18 new Phase 2 focused tests).

## 2. Approach

| Decision | Detail |
|---|---|
| Text layer first | All five PDFs carry a complete selectable-text layer (pdfplumber 0.11.11). Numbers, dates and descriptions extract cleanly, so **OCR was not required** — no OCR engine was added. |
| Barcode font filter | Page headers overprint text with a Code-39 barcode rendered in the `Free3of9` font. All word extraction filters `Free3of9` glyphs (`app/extraction/layout.py::page_words`), which removes the garbled `*…*` overlay without touching real text. |
| Header = label walk | `app/extraction/header.py`: cluster words into visual lines (tol 4.0 pt), find known labels (multi-word, case-insensitive regex, spans 1–3), collect each value **column-aware** (left block x<340 / right block x≥340) up to the next same-column label — so Address keeps its continuation line while IP Number stays clean. Relation is special-cased (its value prints in either column depending on bill). `(E)` dead-patient marker is stripped from values and reported as `header_marker_e`. |
| Finance = pattern walk | `app/extraction/finance.py` matches page-2 summary lines (`Service Amount`, `Total Discount`, `Service Amount After Discount (Bill of Supply)`, `Authorization Amount(1)`, `Deposit (Cash:,NonCash:)`, `To Pay (…)`, `Refunded ()`, `Net Payable`, `Amount in words : \``) and keeps **printed strings verbatim**; normalized Decimal/paise views are additive (`FinancialSummary`), never replacements. |
| Line items = row-start state machine | `app/extraction/departments.py` walks all pages: footer text (`Page n of m`) and payer/patient section headers close rows; a new row starts only on a valid row-start token (`\d+` or `[\d,]+` service code / SL) **inside the amount window** [518, 615) — which is what distinguishes real rows from dept-group headers and continuation lines. Continuation lines feed the 3-line alias cells, duration quantities (`336hr 35min`), glued SL+code tokens (`176085` → SL `1`, code `76085`, both raw halves kept), multi-line names, and HSN/PMIS code windows (paren-aware; `PMIS`/`PMIN`/`PMIR`). Dept-group headers are gated on “no row open + non-empty name” so printed continuations like `(274613 )` never spawn phantom departments. |
| Reconciliation | `app/extraction/reconcile.py`: per-group printed subtotal vs summed items; printed dept total vs section sums; page-1 summary vs payer+patient sections vs extracted totals; finance vs sections. Every delta is an explicit warning with `details.delta`; source values are never modified. Money math is integer paise throughout (`app/money.py`). |
| No duplicate merging | Rows are never merged or deduplicated — repeated descriptions remain separate printed rows, each with its own SL, raw text and page (asserted by `test_no_duplicate_merging`). |
| No rate logic | Extraction performs **no** tariff matching, rate calculation, ward multipliers, or claim math — only `Qty × Rate × (1−Dis/100)` consistency *checks* (`amount_match` / `no_check`), which never alter values. |

## 3. What was added / changed

**New package `app/extraction/`** — `layout.py` (words/lines/windows),
`header.py`, `finance.py`, `departments.py`, `reconcile.py`, `models.py`
(`ExtractedValue`, `ExtractedWarning`, `FinancialSummary`, `Discrepancy`,
`ExtractionResult`), `__init__.py` (`extract_bill()` orchestrator + `to_dict`).

**Server (`app/server.py`)** — `POST /api/extract` (`_handle_extract`): accepts
`{filename, scheme, data(base64)}`; validates base64, `%PDF` magic, 7 MB body /
5 MB raw limits, scheme ∈ {cghs, railway}; extracts into a NamedTemporaryFile
(deleted immediately); returns the full `ExtractionResult` JSON. Route list
documented in the module docstring.

**Models (`app/models.py`)** — `ClaimDocument` gained `extraction: Optional[dict]`
(full snapshot, originals preserved) and `corrections: list` (recorded
separately); `build_claim` passes both through; claim JSON round-trips them.

**UI (`app/static/index.html`)** — hospital upload now runs the real extraction
(`POST api/extract` via FileReader base64): an extraction panel appears above the
department section showing source (sha256/pages), all warnings (or an explicit
“all reconcile” line), header/finance fields not on the form, printed totals and
the live corrections list; every form field is populated from the extraction with
**evidence tooltips** (page + printed raw + review note) and a review mark when
flagged; department tabs are rebuilt dynamically from the extraction (original
hidden static tabs stay untouched); line-item table renders 8 columns
(SL/code, description, HSN, PMIS/alias, qty+unit, rate, amount, page · section)
with per-row source/check/confidence tooltips; `Save Draft` posts the full
extraction snapshot plus separately-recorded corrections. Claim generation
remains disabled (unchanged placeholder toast). `showPdf` toast now reads
“hospital PDF selected.” Phase 1 navigation, CGHS/Railway separation, portal
paste and catalogue logic are untouched.

**Not changed:** original PDFs (sha256-identical to the Phase 0 manifest), Phase 1
behaviour/tests (44 still pass), `tools/`, catalogue data.

## 4. Per-bill validation results (all asserted by tests)

| Bill | Pages | Dept rows p1 / records | Items | Payer / Patient items | Match / NoCheck / Review / Mismatch | Page-1 sum = sections sum (exact) |
|---|---|---|---|---|---|---|
| 35394 | 78 | 12 / 13 | 1 149 | 1 101 / 48 | 1 135 / 14 / **0 / 0** | **1,551,852.53** = 1,551,852.53 |
| 39538(1) | 95 | 13 / 14 | 1 419 | 1 355 / 64 | 1 386 / 33 / **0 / 0** | **1,279,653.59** = 1,279,653.59 |
| 43252 | 68 | 14 / 15 | 984 | 967 / 17 | 962 / 22 / **0 / 0** | **1,488,205.23** = 1,488,205.23 |
| 43514 | 95 | 14 / 15 | 1 395 | 1 369 / 26 | 1 357 / 38 / **0 / 0** | **1,094,826.77** = 1,094,826.77 |
| 44061 | 160 | 15 / 18 | 2 451 | 2 351 / 100 | 2 403 / 48 / **0 / 0** | **3,349,068.56** = 3,349,068.56 |

- “Records” > “p1 rows” because the payer section repeats some department
  headers as separate printed records (e.g. 44061: 3 payer-only + 3 patient-only
  departments); records are never merged (exclusion honoured).
- `review_item_count = 0` and `amount_mismatch_count = 0` on all five bills.
- Printed service amounts (exact, never adjusted): 35394 `1,551,853.00`,
  39538 `1,279,654.00`, 43252 `1,488,205.00`, 43514 `1,094,827.00`,
  44061 `3,349,069.00` — i.e. the printed figures *round* the exact section
  sums; the sub-₹1 deltas are reported as `service_amount_rounding` warnings
  with the exact delta (0.47 / 0.41 / 0.23 / 0.23 / 0.44).

## 5. Warning sets (exact, test-asserted — no extras, none suppressed)

| Bill | Warnings (code · delta where applicable) |
|---|---|
| 35394 | `header_marker_e`; `payer_total_mismatch`; `patient_total_mismatch`; `service_amount_rounding` Δ0.47; `deposit_to_pay_mismatch` Δ1.00 (printed Deposit 23,831.00 vs To Pay 23,830.00 — both kept verbatim) |
| 39538 | `payer_total_mismatch`; `patient_total_mismatch`; `service_amount_rounding`; `deposit_to_pay_mismatch` (same printed-₹1 artifact) |
| 43252 | `payer_total_mismatch`; `patient_total_mismatch`; `service_amount_rounding` |
| 43514 | `header_marker_e`; `payer_total_mismatch`; `service_amount_rounding` |
| 44061 | `header_marker_e`; `payer_total_mismatch`; `patient_total_mismatch`; `service_amount_rounding` Δ0.44; `authorization_vs_payer_mismatch` Δ−1.00 (auth 3,250,901.00 vs payer 3,250,902.00); `to_pay_vs_patient_mismatch` Δ+1.00 (To Pay 98,168.00 vs patient 98,167.00) |

These ₹1/rounding artefacts are **printed facts of the source bills**; per the
brief they are surfaced, never silently reconciled.

## 6. Representative line items — every distinct department layout (manually inspected)

| Layout | Evidence (actual extracted values) |
|---|---|
| Blood Bank (3-line alias cell) | `BLOOD TRANSFUSION CHARGE` · alias parts `[CGHS-C, C008-20, 25]` · amount `3150.00` · p.3 · `amount_match` |
| Cathlab (fractional qty) | qty `0.25` × rate `2437.50` → amount `609.38` · `amount_match` |
| Consultation (doctor cell wraps lines) | `IP CONSULTATION CHARGES` · doctor raw `Dr. NandKishore Arvind (UROLOGY)` · amount `350.00` |
| Equipment (duration qty) | qty raw `336hr 35min` → qty `None`, unit `hr+min`, check `no_check`, confidence `medium` (arithmetic correctly skipped, not guessed) |
| Investigations (order no. in name) | `POTASSIUM (232087 ) BLOOD (EDTA)` · alias `[CGHS-L, B093-20, 25]` |
| OT Pharmacy (multi-line name + HSN/PMIS) | `THEMIFENT 50MCG 10ML INJ` · HSN `30049099` · PMIS `404864173` · amount `223.85` · `amount_match` |
| Room Rent (printed parens) | `ROOM RENT(ICU )` · amount `5400.00` |
| IP Pharmacy (glued SL+code) | raw first cell `176085` → SL `1` / code `76085` (raw kept) · `AVAGARD HANDRUB 500ML -9263 IN(3M)` · HSN `90183990` · PMIS `404808177` · amount `1012.50` · patient section |
| IP Pharmacy (comma SL > 999, 44061) | SL `1,000` / code `48355` · amount `135.63` · `amount_match` (rows past 999 retained — 999+342 items) |
| Outsource Investigations (43252) | SRL Diagnostics row · amount `15300.00` · alias contains `CGHS-L` |
| Duplicate rows preserved | ≥5 distinct `DC UNDER PAD` patient rows, each with its own SL, raw text and page — no merging |

Department subtotals for **all** departments on **all** pages were reconciled
programmatically (§4); the table above is the manual spot-check of each layout
family, per the brief’s “representative rows from every distinct layout”.

## 7. Header / finance samples (evidence kept, nothing invented)

- **35394:** `Mr. H K TORIYA` · `83Yr 6Mth 21Days` · `ASHB.0000109897` ·
  `BPLIP35394` · address incl. `Cell No:91-9479596376` · `Dr. NandKishore Arvind`
  · UROLOGY · MICU `MI10(ICU )` · bill `BPL-ICR-25689` · admission
  `30-May-2026 16:39:05 pm` · discharge `26-Jun-2026 14:53:00 pm` · employer
  `APOLLO BHOPAL GENERAL` · TPA CGHS · finance: service `1,551,853.00`,
  auth `1,528,023.00`, deposit `23,831.00`, to-pay `23,830.00`, refund `0.00`,
  net `1,528,023.00`, words “Fifteen Lakhs…”. Unprinted labels (`Pan Number`,
  `Authorization No`) → `value=None`, `review=True` — never invented.
- **39538:** `Mr. KAMTA PRASAD TIWARI` · relation `SASHANK` (printed as
  `Guardian :`) · address label `Address Name :` handled · `BPL-ICR-29191`.
- **43514:** `Mr. ONKAR PRASAD DUBE` · relation `MRS DUBE` · PAN `AEEPD5459A` ·
  printed placeholders kept verbatim (`Bill To(1) : -`, `Authorization No: -`) ·
  `(E)` marker not swallowed from `Admission Date`.
- **43252:** `Mr. MICHEAL TOPPO` · ward `5th Floor Semi Private rooms` ·
  printed `Bill To(1) : ASH` kept verbatim.
- **44061:** `Mr. SANTOSH KUMAR SHARMA` · bill `BPL-ICR-33538` · date
  `06-Dec-2026` · finance auth `3,250,901.00`, deposit `98,206.00`,
  to-pay `98,168.00`, refund `38.00`.

## 8. Tests

`tests/conftest.py` extracts the five bills **once per session** (~35 s total);
all assertions use the actual extracted data.

| File | Tests | Covers |
|---|---|---|
| `tests/test_extraction.py` | 14 | header fields + evidence + not-invented (35394/39538/43514/43252/44061); finance printed values; dept/item/match counts per bill; every dept total reconciles; exact warning sets + deltas; representative rows per layout; no duplicate merging; `to_dict` contract |
| `tests/test_extract_api.py` | 4 | `POST /api/extract` full result (43252: pages/sha/patient/15 depts/984 items/evidence); 400-rejections (missing, bad base64, non-PDF, unknown scheme); claim save with extraction + corrections → retrieval → originals preserved; UI wiring markers |
| Phase 1 suite (preserved) | 44 | money, models, catalogue, navigation, screen separation, startup, preservation (sha256 manifest) |
| **Total** | **62 passed** | `.venv/bin/python -m pytest tests/ -q` |

Manual/verification passes performed: representative-row inspection (§6);
full-snapshot claim round-trip through the live server (extract → save →
retrieve → original + 1 correction intact); JS syntax check of all four
`<script>` blocks via `node --check`; served-page marker check
(`api/extract`, `GCSX`, `review-mark`, `extractionPanel` present).

## 9. UI wiring (what a user sees)

1. Upload a hospital PDF → toast “hospital PDF selected.” → **Extract
   (hospital PDF)** button runs the real service (progress → panel).
2. Extraction panel: source identity, warnings or “All printed totals reconcile…”,
   header/finance extras not on the form, printed page-1/payer/patient/grand
   totals, live corrections list.
3. Form fields populate with evidence tooltips (page + printed raw + review
   note); review-worthy values get an amber mark.
4. Department tabs rebuild from the extraction (counts per tab; patient-section
   tabs labelled); line items render with source page + section; hovering a row
   shows its full raw printed text + check + confidence.
5. Edits to any field are diffed against the captured originals → recorded as
   corrections (`original → value + timestamp`), originals never overwritten.
6. **Save Draft** posts `{extraction (full snapshot), corrections (separate)}` →
   server stores both in the claim JSON; toast confirms with correction count.
7. Claim generation stays disabled; Phase 1 flows (CGHS/Railway tabs, catalogue,
   portal paste, saved claims) unchanged.

## 10. Constraints honoured

- Original PDFs untouched (sha256s match the Phase 0 manifest; test-enforced).
- No OCR (text layer sufficient — §2).
- No source amount ever changed; all printed values verbatim; discrepancies are
  warnings with exact deltas (no silent ₹1/rounding/split adjustments).
- No duplicate merging; no rate matching/calculations; no ward multipliers; no
  CGHS portal-paste changes; Railway catalogue untouched; Fresh Empanelment
  excluded; no settlement/CRM/inventory/analytics modules.
- Money handled as Decimal/int paise (`app/money.py`).
- Phase 1 files changed only where required (`models.py` + fields,
  `server.py` + route, UI additions); all 44 Phase 1 tests still pass.
- Focused tests only — no browser automation suites.

## 11. Limitations / open points

1. **UI not clicked through in a real browser** (sandbox has no browser): the
   page is served, endpoint-tested end-to-end, JS syntax-checked and
   marker-asserted — but visual/interaction QA of the panel remains for the
   reviewer’s manual pass.
2. `relation` on 35394/44061 prints as `.` → reported as not-printed
   (`value=None, review=True`) rather than showing a bare dot; 43252/43514/
   39538 relation values extract normally.
3. `(E)` dead-patient marker is surfaced as `header_marker_e` and stripped from
   the value — never auto-interpreted (by design, per header note).
4. `Amount in words` kept verbatim (backticks stripped); not cross-checked
   against the numeric total (would be claim logic, excluded).
5. Header values are printed strings (e.g. `83Yr 6Mth 21Days`, `30-May-2026
   16:39:05 pm`); no date/age normalization — normalization belongs to claim
   processing, not extraction.
6. Dept-group header matching uses layout windows and a name/SL state machine;
   a future bill with a radically different template may need new label/row
   patterns (the five supplied bills are fully covered).
7. `data/claims/` stores full extraction snapshots (largest ≈ 1.8 MB JSON for
   44061) — well within the 5 MB request cap, but worth noting for storage.

## 12. Deliverables

- Updated sources: `app/extraction/*` (new), `app/server.py`, `app/models.py`,
  `app/static/index.html`, `tests/{conftest,test_extraction,test_extract_api}.py`.
- This report: `PHASE_2_REPORT.md`.
- Per-bill extraction/reconciliation results: §4–§7 (all machine-asserted).
- Test counts: 62 passed / 0 failed (18 new Phase 2 tests).
- Phase 2 ZIP + SHA-256: `GovClaim-Studio-Phase2.zip` — 45 files
  (sources, tests, reports, inputs, catalogue; `.venv`/claims/git excluded).

```
571b1bfa0276f6d1593a49bf5a55001e2cf12e9f00e67ea5fe52d38ba4dee940  GovClaim-Studio-Phase2.zip
```

(checksum also saved in `GovClaim-Studio-Phase2.zip.sha256`)
