# PHASE 8 REPORT — Claim PDF Generation and Department-Wise Annexures

**Date:** 2026-12-14 · **Branch:** `arena/188bdcde-govclaim-studio` ·
**Baseline:** Phase 7 (`8b3bdbe`) · **Status:** complete, stopping for
review — Phase 9 will not start without explicit approval.

---

## 1. Objective and delivered scope

Phase 8 turns the saved claim draft into a **printable A4 claim document
with department-wise annexures**, with two separate user actions:

1. **Preview Draft PDF** — always available for a saved claim, clearly
   marked as draft, may show warnings.
2. **Finalize Claim PDF** — refuses (HTTP 409) while critical review
   items are unresolved and lists **every blocking reason explicitly**;
   when it succeeds it still produces a *draft* document
   (`submission_ready: false` — no official template exists to verify).

Delivered:

| Area | Change |
|---|---|
| `app/pdfgen.py` (new) | A4 draft builder (fpdf2 + DejaVu TTF), validation gate, two-pass `Page X of Y` |
| `app/server.py` | `GET /api/claims/<scheme>/<id>/pdf/preview`, `POST /api/claims/<scheme>/<id>/pdf/finalize` |
| `app/static/index.html` | Real handlers for both buttons on both schemes; fake "layout preview" modal removed; `GCSX.claimIdFor` |
| `requirements.txt` | `fpdf2>=2.9` (+ DejaVu system font note) |
| `tests/test_claim_pdf.py` | 16 mandated scenario tests (synthetic) |
| `tests/private/test_claim_pdf_private.py` | 5 real-bill tests (neutral `BILL_1..BILL_5` labels) |
| `.gitignore` | `output/` (sample PDFs + visual renders) |

No extraction rule, catalogue file, rate rule or crosswalk behaviour was
modified. No official CGHS/Railway form, portal field or Railway rate
was invented.

## 2. Document design (both schemes)

Page furniture on **every** page: draft banner footer
(`DRAFT — PORTAL FORMAT NOT VERIFIED` for CGHS /
`DRAFT — RAILWAY FORMAT NOT VERIFIED` for Railway), claim id, and
`Page X / Y` (two-pass render so the total is exact).

Numbered body sections:

1. **Patient & admission details** — hospital-bill source, evidence
   page refs where available.
2. **Hospital bill information** — bill number/date/type, extraction
   source file + SHA-256 + page count.
3. **Financial summary (source values — not corrected)**
   - 3a reviewed summary as saved on the claim;
   - 3b printed amounts **verbatim** from the bill (original labels);
   - 3c printed totals extracted from the bill.
4. **Reconciliation summary** — per-department computed payer vs
   patient-payable subtotals (never added into each other), printed vs
   computed table with original `DIFFERENCE …` values, warnings with
   their original messages. Discrepancies are displayed, never fixed.
5. **Portal claim paste — ORIGINAL TEXT** — parse/mapping status,
   conservative-parse rows only when they exist (labelled "NOT a
   verified portal layout"), reviewed corrections listed **separately
   from** the untouched raw paste, raw text rendered verbatim in
   original order in a monospace block, unrecognized content retained.
   Railway without a supplied paste: "section omitted, nothing
   invented".
6. **Duplicate & composite review** — recorded decisions (decision +
   status distinguishable), `MERGED PRESENTATION (approved · counted
   ONCE …)` blocks linked to their original rows and explicitly *not*
   added to annexure subtotals, `PENDING — awaiting manual review`
   table for undecided candidates, composite reference table
   (`financial_split: No`).
7. **Rates & ward rules** — ward multiplier labels (General ×1.10 /
   Semi-Private ×1.00 / Private ×1.15) as labels only, procedure-only
   scope sentence, `production calculation: DISABLED`, **APPROVED
   MAPPINGS** table (human decisions) strictly separated from
   **CANDIDATE RATES — NOT APPROVED**; no candidate rate ever appears
   as approved; no New/Fresh Empanelment or ±5% rule anywhere.
8. **Document limitations & verification status** — scheme-aware
   wording (a Railway document never names CGHS and vice versa).

**Annexures** — one numbered, titled annexure per department present
(`Annexure N — <name>`), each starting on a new page, with a repeated
table header across page breaks:

| Column | Content |
|---|---|
| Sl | original serial |
| Item description | verbatim, multiline preserved, wrapped (never clipped) |
| Code / HSN / PMIS references | stacked refs incl. `+`/`++` composites + `COMPOSITE (amount shown once)` tag |
| Qty / Unit / Rate / Amount | original printed strings |
| Payer group | Payer / Patient-payable |
| Source | `p.<source page>` |

Followed by computed payer + patient-payable subtotals and the printed
department total(s), then any approved merged presentations for that
department. Rows are never dropped for formatting reasons.

**Filenames:** `<scheme>_<claim_id>_claim_draft.pdf` — scheme + claim id
only, no patient identifiers.

## 3. Finalization gate (explicit blocking reasons)

`POST …/pdf/finalize` returns **409** with `blocking: [{code, message}]`
while any of these exist:

| Code | Meaning |
|---|---|
| `missing_extraction` | no hospital-bill extraction attached |
| `missing_patient_name` | required patient field empty |
| `missing_bill_identifier` | no bill number, UHID or IP number |
| `unresolved_duplicate_candidates` | ≥1 candidate group without an active approve/reject/keep-separate decision |
| `pending_rate_review` | ≥1 procedure item without an approved manual mapping |
| `railway_catalogue_pending` | Railway catalogue not imported (scheme-specific) |
| `extraction_errors` | extraction warnings at severity `error` |

Non-blocking **notices** always returned with either action:
`official_template_not_verified`, `portal_format_not_verified`
(CGHS with paste) / `portal_paste_absent`, `portal_awaiting_sample` /
`portal_absent` (Railway), `production_rates_disabled`. Preview and
finalize responses both carry `submission_ready: false` — the document
can never claim verified official status.

## 4. Tests — exact results

**Distributable (synthetic, `tests/test_claim_pdf.py`) — 16/16 passed:**

| # | Test | Mandated scenario |
|---|---|---|
| 1 | `test_cghs_draft_pdf_generation` | CGHS draft generation |
| 2 | `test_railway_draft_pdf_generation_synthetic` | Railway draft (synthetic) |
| 3 | `test_portal_paste_preserved_verbatim` | portal paste preservation |
| 4 | `test_annexure_completeness` | annexure completeness |
| 5 | `test_department_totals` | department totals |
| 6 | `test_financial_summary_and_rounding` | financial summary + rounding |
| 7 | `test_composite_amount_preserved` | composite amount preservation |
| 8 | `test_approved_duplicate_presentation_no_double_count` | approved merge, no double count |
| 9 | `test_pending_duplicates_visible_and_block_finalize` | pending dups visible + blocked |
| 10 | `test_candidate_never_shown_as_approved` | candidate never shown approved |
| 11 | `test_missing_catalogue_no_fabricated_rate` | missing catalogue → no rate |
| 12 | `test_missing_portal_sample_no_invented_layout` | no invented portal layout |
| 13 | `test_page_numbering_and_multi_page_tables` | Page X/Y + repeated headers (120 rows) |
| 14 | `test_source_information_text_extraction` | source info via text extraction |
| 15 | `test_scheme_isolation` | scheme isolation |
| 16 | `test_save_reopen_regenerate_and_finalize` | save/reopen/regenerate + successful gate |

**Private real-bill (`tests/private/test_claim_pdf_private.py`) —
5/5 passed** (172.53 s): one parametrized test per actual bill, neutral
labels only — banner + `Page X of Y` on every page, one annexure per
extracted department, **100 % row/description preservation** (every
unique `description_raw` found in the extracted text), recomputed
department subtotals present, finalize blockers reported per bill,
neutral filename.

**Full suite:** **214 passed / 0 failed / 0 skipped** in 301.71 s
(baseline 193 + 21 new). Previously green suites (navigation, screen
separation, extract API) were updated only where they asserted the old
"generation disabled" placeholder state.

**Static smoke:** served page shows 2× `Preview Draft PDF`, 2×
`Finalize Claim PDF`, no `disabled`, no modal, both endpoints wired;
preview returns a 3-page banner-marked PDF; finalize on a clean claim
returns 200 with `submission_ready: false`.

## 5. Per-scheme PDF verification

**CGHS — verified end-to-end.** 16 synthetic scenario tests + 5 real
bills. Sample draft PDFs generated from the private inputs (workspace
only, gitignored, excluded from the ZIP):

| Sample | Pages | Bytes | Finalize blockers reported |
|---|---|---|---|
| `cghs_bill_1_sample_claim_draft.pdf` | 72 | 289,667 | dup candidates + pending rates |
| `cghs_bill_2_sample_claim_draft.pdf` | 86 | 344,182 | dup candidates + pending rates |
| `cghs_bill_3_sample_claim_draft.pdf` | 65 | 260,803 | dup candidates + pending rates |
| `cghs_bill_4_sample_claim_draft.pdf` | 89 | 337,566 | dup candidates + pending rates |
| `cghs_bill_5_sample_claim_draft.pdf` | 142 | 546,969 | dup candidates + pending rates |

**Railway — verified synthetically only.** Banner on every page,
missing patient/bill/portal information shown as `—` placeholders with
explicit "section omitted, nothing invented" wording, pending-catalogue
status with no fabricated rates, finalize blocked with
`railway_catalogue_pending`, and cross-scheme isolation in **both**
directions (no `CGHS` wording/codes in the Railway document, no
`RAILWAY` wording in the CGHS document). **No Railway bill PDFs exist
in this workspace**, so no real Railway document could be produced —
carried as a blocker.

## 6. Visual verification (reported separately from automated tests)

Rendered PNGs live in `output/pdf_samples/` (`*_page1.png`,
`*_annexure.png`, gitignored). Manual inspection results:

* **Title page:** hierarchy (title → amber draft banner → meta grid →
  numbered sections) renders cleanly; tables are white cells with black
  text; footer shows banner + claim id + `Page 1 / N`; no overlap or
  clipping; long values (address, SHA-256, authorization text) wrap
  inside their cells.
* **Annexure page:** `Annexure 1 — Blood Bank Procedure` band, subtotal
  note (computed payer/patient + printed totals), full column set,
  multiline reference stacks (`1D56185 / CGHS-C / CDB-20 / 25`)
  preserved line-by-line, source page column filled, repeated header
  usable across page breaks.
* **Bug found *only* visually (fixed):** after a dark section band,
  fpdf2 inherited the section's fill/text colour into the following
  tables, rendering data cells dark-on-dark. Automated tests could not
  catch this (text extraction is colour-independent). Fixed by pinning
  fill/text colours in `section()`, `banner_box()`, `kv_grid()` and
  `data_table()` (plus explicit heading text colour) and re-verified on
  re-rendered samples.

## 7. Inputs, privacy and exclusions

* Sample PDFs derive **only** from the five private workspace bills;
  they and all visual renders sit in `output/pdf_samples/`
  (`.gitignore` → `output/`), are **not committed** and are **excluded
  from the ZIP**.
* Original patient PDFs and `PROJECT_INPUT_AUDIT.md` are not in the
  ZIP; distributable tests contain no patient-identifying data (private
  tests use `BILL_1..BILL_5` neutral labels and runtime-derived
  expectations only).
* PDF filenames contain scheme + claim id only.
* Forbidden-content scan of the ZIP: no patient PDFs, no
  `PROJECT_INPUT_AUDIT.md`, no `output/`, no `tests/private/`, no
  runtime `railway_rates.json`.

## 8. Known limitations / blockers carried forward

1. **No official claim PDF template** (never supplied) — every Phase 8
   document is an application draft; official format remains
   unverified. Hard blocker for any "official" claim.
2. **No Railway bill PDFs** — Railway documents verified synthetically
   only.
3. **No Railway portal sample** — raw capture + `awaiting_sample`
   only; no Railway portal layout is rendered.
4. **No CGHS portal-paste sample** (Phase 3 §5) — conservative line
   parse only; scalar field mappings stay `awaiting_sample`.
5. **`base_rate_column` unconfirmed** — production rate calculation
   stays disabled; ward multipliers are labels only.
6. **Railway rate catalogue pending** import in this workspace.
7. Extraction rules unchanged (no demonstrated defect required one).

## 9. Deliverables

* Updated sources: `app/pdfgen.py`, `app/server.py`,
  `app/static/index.html`, `requirements.txt`, `.gitignore`.
* `PHASE_8_REPORT.md` (this file).
* Tests: `tests/test_claim_pdf.py` (16),
  `tests/private/test_claim_pdf_private.py` (5);
  `tests/test_navigation.py`, `tests/test_extract_api.py` updated for
  the enabled, wired actions.
* Sample draft PDFs + visual renders in `output/pdf_samples/`
  (workspace-only, gitignored, ZIP-excluded).
* Phase 8 backup ZIP + SHA-256 sidecar:
  `GovClaim-Studio-Release-Phase8.zip` — **54 entries / 2,075,173
  bytes**, SHA-256
  `1958f0311b77ae2efaf9522158870efc8e73b76d9daa2bf679e61db6cabccae1`
  (sidecar committed; ZIP itself gitignored per repo policy; Phase 7
  manifest (51) ⊆ Phase 8 +3 new distributable files; forbidden-content
  scan clean — no patient PDFs, no `PROJECT_INPUT_AUDIT.md`, no
  `output/`, no `tests/private/`, no runtime `railway_rates.json`)

## 10. Git history disclosure (carried forward)

The 5 patient PDFs and `PROJECT_INPUT_AUDIT.md` exist in **pushed**
history via merges `56c88a9` and `296f752`. Git history is forward-only
(no rewrite). Neither file is in any Phase 8 deliverable.

## 11. Blockers requiring your input

1. Confirm the **Semi-Private base-rate column** (production calc stays
   off until then).
2. Supply a **Railway rate catalogue** (or confirm pending status
   stands).
3. Supply a **Railway portal sample** and a **CGHS portal-paste
   sample**.
4. Supply the **official claim PDF template** if verified-format
   output is ever required.
5. Supply **Railway bill PDF(s)** for real-document Railway validation.

---

**Phase 8 complete. Stopping here for review — Phase 9 will not start
without explicit approval.**
