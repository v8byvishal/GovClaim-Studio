# Phase 2 Report — Hospital Bill PDF Extraction

**Branch:** `arena/188bdcde-govclaim-studio` (from `main@56c88a9`) · **Date:** 2026-12-11
**Status:** complete — extraction core, API, and UI wiring implemented and verified
against all five source bills. **Sanitized for distribution in Phase 2.1**: the five
source documents are private patient records, so they are referred to only as
**Bill A … Bill E**, and no patient names, UHIDs, IP numbers, phone numbers,
addresses, bill numbers, or per-bill financial figures are reproduced here. Exact
values are asserted by the **private test suite** (`tests/private/`, run only in the
private workspace, never distributed).

---

## 1. Scope and outcome

Phase 2 extracts structured data from the five original hospital bill PDFs
(Bill A … Bill E) and wires the existing hospital-PDF upload in the UI to the real
service. Outcome:

- **All five bills pass full reconciliation** — every printed department subtotal
  equals the independently summed line items *exactly*, and the page-1 department
  summary equals the sum of payer + patient sections *exactly*. Zero group/total
  mismatches, zero amount mismatches, zero review-flagged items on every bill.
- Every extracted value carries **original printed text + page/location evidence**;
  nothing is invented, and printed discrepancies are reported as warnings with
  exact deltas — **no source amount was ever adjusted**.
- **No OCR was needed or used** (justification in §2).
- Tests: **83 passed** (see §8) — 61 distributable + 22 private-source.

## 2. Approach

| Decision | Detail |
|---|---|
| Text layer first | All five PDFs carry a complete selectable-text layer (pdfplumber 0.11.11). Numbers, dates and descriptions extract cleanly, so **OCR was not required** — no OCR engine was added. |
| Barcode font filter | Page headers overprint text with a Code-39 barcode rendered in the `Free3of9` font. All word extraction filters `Free3of9` glyphs (`app/extraction/layout.py::page_words`), which removes the garbled `*…*` overlay without touching real text. |
| Header = label walk | `app/extraction/header.py`: cluster words into visual lines (tol 4.0 pt), find known labels (multi-word, case-insensitive regex, spans 1–3), collect each value **column-aware** (left block x<340 / right block x≥340) up to the next same-column label — so Address keeps its continuation line while IP Number stays clean. Relation is special-cased (its value prints in either column depending on bill). `(E)` dead-patient marker is stripped from values and reported as `header_marker_e`. |
| Finance = pattern walk | `app/extraction/finance.py` matches page-2 summary lines (service amount, discount, after-discount, authorization, deposit cash/non-cash split, to-pay cash/non-cash split, refund, net payable, amount in words) and keeps **printed strings verbatim**; normalized Decimal/paise views are additive (`FinancialSummary`), never replacements. |
| Line items = row-start state machine | `app/extraction/departments.py` walks all pages: footer text and payer/patient section headers close rows; a new row starts only on a valid row-start token inside the amount window — which distinguishes real rows from dept-group headers and continuation lines. Continuation lines feed 3-line alias cells, duration quantities, glued SL+code tokens (both raw halves kept), multi-line names, and paren-aware HSN/PMIS code windows. Dept-group headers are gated on “no row open + non-empty name” so printed continuations never spawn phantom departments. |
| Reconciliation | `app/extraction/reconcile.py`: per-group printed subtotal vs summed items; printed dept total vs section sums; page-1 summary vs payer+patient sections vs extracted totals; finance vs sections. Every delta is an explicit warning with `details.delta`; source values are never modified. Money math is integer paise throughout (`app/money.py`). |
| No duplicate merging | Rows are never merged or deduplicated — repeated descriptions remain separate printed rows, each with its own SL, raw text and page (asserted by `test_no_duplicate_merging`). |
| No rate logic | Extraction performs **no** tariff matching, rate calculation, ward multipliers, or claim math — only a printed `Qty × Rate × (1−Dis/100)` consistency *check* (`amount_match` / `no_check`), which never alters values. |

## 3. What was added / changed

**New package `app/extraction/`** — `layout.py`, `header.py`, `finance.py`,
`departments.py`, `reconcile.py`, `models.py` (`ExtractedValue`,
`ExtractedWarning`, `FinancialSummary`, `Discrepancy`, `ExtractionResult`),
`__init__.py` (`extract_bill()` orchestrator; accepts a path, raw bytes, or an
in-memory stream — see Phase 2.1, §4).

**Server (`app/server.py`)** — `POST /api/extract`: accepts
`{filename, scheme, data(base64)}`; validates base64, `%PDF` magic, size limits
and scheme; extracts **entirely in memory** (no temporary file is written for
uploaded PDFs); returns the full `ExtractionResult` JSON.

**Models (`app/models.py`)** — `ClaimDocument` gained `extraction: Optional[dict]`
(full snapshot, originals preserved) and `corrections: list` (recorded
separately); both round-trip through claim JSON.

**UI (`app/static/index.html`)** — hospital upload runs the real extraction:
extraction panel (source identity, warnings or explicit “all reconcile” line,
header/finance extras, printed totals, live corrections list), evidence tooltips
(page + printed raw + review note) with review marks, dynamic department tabs,
8-column line-item table with per-row source/check/confidence tooltips, and a
save path that posts the full extraction snapshot plus separately-recorded
corrections. Claim generation remains disabled. Phase 1 navigation,
CGHS/Railway separation, portal paste and catalogue logic are untouched.
(Phase 2.1 corrected the Deposit/To Pay cash-vs-total field mapping — see the
Phase 2.1 correction report.)

**Not changed:** original PDFs (integrity enforced by the private manifest
test), Phase 1 behaviour/tests, `tools/`, catalogue data.

## 4. Per-bill validation results (all asserted by private tests)

| Bill | Pages | Dept rows p1 / records | Items | Payer / Patient items | Match / NoCheck / Review / Mismatch | Page-1 sum = sections sum |
|---|---|---|---|---|---|---|
| Bill A | 78 | 12 / 13 | 1 149 | 1 101 / 48 | 1 135 / 14 / **0 / 0** | exact |
| Bill B | 95 | 13 / 14 | 1 419 | 1 355 / 64 | 1 386 / 33 / **0 / 0** | exact |
| Bill C | 68 | 14 / 15 | 984 | 967 / 17 | 962 / 22 / **0 / 0** | exact |
| Bill D | 95 | 14 / 15 | 1 395 | 1 369 / 26 | 1 357 / 38 / **0 / 0** | exact |
| Bill E | 160 | 15 / 18 | 2 451 | 2 351 / 100 | 2 403 / 48 / **0 / 0** | exact |

- “Records” > “p1 rows” because the payer section repeats some department
  headers as separate printed records; records are never merged (exclusion
  honoured).
- The printed service amounts *round* the exact section sums on every bill; the
  sub-rupee deltas are reported as `service_amount_rounding` warnings with the
  exact delta (asserted in private tests; figures not reproduced here).
- Per-bill printed financial figures, warning deltas and header values are
  intentionally omitted from this document (patient financial details).

## 5. Warning sets (exact, test-asserted — no extras, none suppressed)

| Bill | Warning codes present |
|---|---|
| Bill A | `header_marker_e`; `payer_total_mismatch`; `patient_total_mismatch`; `service_amount_rounding`; `deposit_to_pay_mismatch` |
| Bill B | `payer_total_mismatch`; `patient_total_mismatch`; `service_amount_rounding`; `deposit_to_pay_mismatch` |
| Bill C | `payer_total_mismatch`; `patient_total_mismatch`; `service_amount_rounding` |
| Bill D | `header_marker_e`; `payer_total_mismatch`; `service_amount_rounding` |
| Bill E | `header_marker_e`; `payer_total_mismatch`; `patient_total_mismatch`; `service_amount_rounding`; `authorization_vs_payer_mismatch`; `to_pay_vs_patient_mismatch` |

These arise from **printed facts of the source bills** (rupee-level rounding and
split artefacts); per the brief they are surfaced with exact deltas, never
silently reconciled. Exact deltas are asserted in the private suite.

## 6. Department layouts covered (representative-row inspection)

Every distinct layout family in the five bills was inspected row-by-row
(private suite; structural summary only):

- **3-line alias cells** (tariff code stacked on three lines) — all three parts
  captured as separate alias components.
- **Fractional quantities** with arithmetic check performed; non-numeric
  quantities (durations such as `336hr 35min`) correctly skip the arithmetic
  check (`no_check`, medium confidence) instead of guessing.
- **Doctor cells that wrap across lines**, including a trailing speciality in
  parentheses — rejoined into one value with the printed line kept as raw.
- **Item names spanning multiple lines** with HSN/PMIS codes on continuation
  lines — paren-aware code window (`PMIS`/`PMIN`/`PMIR`).
- **Order/reference numbers embedded in item names** — preserved in the name,
  never stripped.
- **Glued SL+code tokens** in the first cell — split into SL and code with both
  raw halves retained as evidence.
- **SL numbers printed with thousands separators** (beyond 999) — treated as
  valid row starts so no rows are absorbed as continuations.
- **Printed parentheses in names** (e.g. room-rent labels) — preserved verbatim.
- **Patient-section rows** — same machinery, tagged with their section.
- **Duplicate descriptions** — never merged; each printed row keeps its own SL,
  amount, raw text and page (dedicated test).

All department subtotals across all pages of all five bills were reconciled
programmatically (§4).

## 7. Header / finance extraction (verified, not reproduced here)

Header fields (patient identity, admission/discharge, doctor, ward/bed, bill
metadata), the page-2 financial summary (including the Deposit and To Pay
cash/non-cash splits and both printed totals), amount-in-words, and unprinted
labels (flagged `value=None, review=True` — never invented) are all verified
against each source bill by the private suite. Exact values are deliberately
absent from this document.

## 8. Tests

Split into **distributable** (`tests/`, synthetic data only — ships in the
release ZIP) and **private-source** (`tests/private/`, requires the original
PDFs — never distributed). `tests/conftest.py` no longer exists; the session
extraction fixtures live in `tests/private/conftest.py` and skip honestly when
the sources are absent.

| Suite | File | Tests |
|---|---|---|
| distributable | `tests/test_security.py` | 11 — localhost default binding (incl. environment-cannot-widen), startup URL, encryption round-trip / no-plaintext / tamper / wrong-key / scheme-isolation+AAD / list+delete, in-memory extraction, endpoint-never-touches-tempfiles |
| distributable | `tests/test_finance_mapping.py` | 4 — UI Deposit/To Pay cash-vs-total mapping regression, inputs on both schemes, server finance keys, save/retrieve of all six values |
| distributable | `tests/test_extract_api.py` | 3 — endpoint rejections, claim save with extraction + corrections (synthetic), UI wiring markers |
| distributable | `tests/test_preservation.py` | 6 — distributable manifest contains no patient PDFs, inputs unmodified, starter/working-copy separation, catalogue values, portal raw, line-item raw |
| distributable | Phase 1 suite (catalogue, money, models, navigation, screen separation, startup) | 37 |
| private | `tests/private/test_extraction_private.py` | 14 — header/finance/counts/reconciliation/warning-sets/representative-rows/no-merge/`to_dict` on all five bills |
| private | `tests/private/test_finance_values_private.py` | 4 — the four cash/non-cash fields + two totals on all five bills, raw-line containment, summary field mapping |
| private | `tests/private/test_preservation_private.py` | 3 — full manifest (incl. patient PDFs + audit doc) integrity |
| private | `tests/private/test_extract_api_private.py` | 1 — extract endpoint on a real bill |
| **Total** | | **83 passed, 0 failed, 0 skipped** (single full run after the Phase 2.1 changes; private inputs available) |

Manual/verification passes: representative-row inspection (§6); full-snapshot
claim round-trip through the live server; JS syntax check of all `<script>`
blocks via `node --check`; served-page marker check. **No browser visual
verification occurred** (no browser in this environment).

## 9. UI wiring (what a user sees)

1. Upload a hospital PDF → toast → **Extract (hospital PDF)** runs the real
   service.
2. Extraction panel: source identity (sha256/pages), warnings or an explicit
   reconciliation-all-clear line, fields not on the form, printed totals, live
   corrections list.
3. Form fields populate with evidence tooltips; review-worthy values get an
   amber mark; department tabs and line-item tables come from the extraction.
4. Edits are diffed against captured originals → recorded as corrections
   (`original → value + timestamp`); originals never overwritten.
5. **Save Draft** posts the full extraction snapshot + separately-recorded
   corrections (stored encrypted at rest since Phase 2.1).
6. Claim generation stays disabled; Phase 1 flows unchanged.

## 10. Constraints honoured

- Original PDFs untouched (private manifest test-enforced); **never included in
  any ZIP**; untracked from Git in Phase 2.1 (history reported, not rewritten).
- No OCR; no source amount ever changed; discrepancies are warnings only.
- No duplicate merging; no rate matching/calculations; no ward multipliers; no
  CGHS portal-paste changes; Railway catalogue untouched; Fresh Empanelment
  excluded; no unrelated modules.
- Money handled as Decimal/int paise (`app/money.py`).
- Focused tests only — no browser automation suites.

## 11. Limitations / open points

1. **UI not clicked through in a real browser** (no browser available): served,
   endpoint-tested end-to-end, JS syntax-checked and marker-asserted — visual QA
   remains for the reviewer.
2. `relation` on two bills prints as a dot placeholder → reported as
   not-printed (`value=None, review=True`).
3. `(E)` dead-patient marker is surfaced as `header_marker_e` and stripped from
   the value — never auto-interpreted (by design).
4. Amount-in-words kept verbatim (backticks stripped); not cross-checked
   against the numeric total (claim logic, excluded).
5. Header values are printed strings; no date/age normalization (belongs to
   claim processing, not extraction).
6. Dept/row matching is template-driven; a radically different future template
   may need new label/row patterns (the five supplied bills are fully covered).
7. Full extraction snapshots are stored with each saved claim (largest ≈1.8 MB
   JSON) — within request limits; now encrypted at rest (Phase 2.1).

## 12. Deliverables

- Updated sources: `app/extraction/*`, `app/server.py`, `app/models.py`,
  `app/static/index.html`, `tests/` (distributable + `tests/private/`).
- This report (sanitized) and `PHASE_2_1_CORRECTION_REPORT.md`.
- Per-bill extraction/reconciliation results: §4–§7 (machine-asserted in the
  private suite).
- Test counts: **83 passed / 0 failed** (61 distributable + 22 private).
- Release ZIP: `GovClaim-Studio-Release-Phase2.1.zip` with SHA-256 sidecar
  `GovClaim-Studio-Release-Phase2.1.zip.sha256` (patient PDFs, patient reports,
  claims, keys and caches excluded — see correction report §4).
