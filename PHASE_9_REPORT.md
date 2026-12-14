# PHASE 9 — Full Application Integration and End-to-End Verification

**Date:** 2026-12-11 (UTC) · **Branch:** `arena/188bdcde-govclaim-studio`
**Status:** Complete — Phase 9 ZIP + SHA-256 sidecar produced. No Windows
packaging/EXE was started (that is Phase 10, pending review of this phase).

ZIP SHA-256: `0d19a5e4a302f583def31d9de4e884b6490b87490b5957c491510cb7549bb548`
(58 entries, 2,100,240 bytes; sidecar `GovClaim-Studio-Release-Phase9.zip.sha256`
committed alongside — Phase 8 packaging precedent: the copy inside the ZIP
carries the pre-sha line above)

---

## 1. Scope and approach

Phase 9 froze scope: **no new features or modules**. Phases 1–8 were
verified as one integrated product through section-based, bounded test
modules; only demonstrated integration defects were fixed (§7 below lists
every fix). Test discipline followed the mandated rules:

* focused test modules written and run first, iterated until green;
* the **complete suite run exactly once** after all fixes were confirmed
  — **246 passed / 0 failed / 0 skipped in 522.97 s**;
* no browser suites exist to run in parallel (and none were started);
* no blocking screenshots were taken in long suites;
* **browser automation is unavailable in this environment** (no
  Playwright/Selenium/Chromium installed) — UI behaviour was verified
  through static source assertions on `app/static/index.html` plus
  API-level flows that mirror the UI handlers; this limitation is stated
  here rather than papered over;
* no test was re-run without a relevant code change during the final
  verification phase.

New/updated test inventory (all distributable unless marked private):

| File | Tests | Covers |
|---|---|---|
| `tests/test_integration_railway.py` | 12 | Railway workflow E2E + cross-scheme isolation (both directions) |
| `tests/test_integration_integrity.py` | 14 | §5 API rate pin, §6 financial, §8 security/persistence, §10 usability |
| `tests/private/test_integration_cghs_private.py` | 6 | 18-step CGHS workflow × 5 real bills + plaintext-leak scan (private) |
| `tests/railway_fixture.py` | — | Clearly labelled synthetic Railway bill generator (helper) |
| `tests/test_navigation.py` | (updated) | Phase 9 label rename assertions |

Suite history: 214 (Phase 8) → **246 (Phase 9, +32)**.

---

## 2. Integration results (Phases 1–8 as one product)

A single server process serves the frozen Phase 1–8 stack end to end:
extraction → portal paste → corrections → duplicates → rates/crosswalk →
Railway catalogue → both PDF generators → AES-256-GCM storage, with the
UI driving the same HTTP API. All integration seams were exercised
through the API in this phase:

* upload → extract → save → reopen → duplicate review → rate match →
  preview/finalize PDF, on real CGHS bills and synthetic Railway data;
* server restart mid-workflow with all state surviving (§8);
* every scheme guard refusing cross-scheme reads/writes (§4).

**Result: no integration defect was found in the backend seams.** All
defects found were UI copy/label issues (§7).

---

## 3. CGHS end-to-end workflow (5 real private bills)

`tests/private/test_integration_cghs_private.py` runs the mandated
18-step workflow for each of the five supplied bills
(`35394.pdf`, `39538(1).pdf`, `43252.pdf`, `43514.pdf`, `44061.pdf`):

| Step group | Result (all 5 bills) |
|---|---|
| 1–4 start/upload/extract/review header | PASS — patient name, bill number, >50 items each |
| 5 financial review | PASS — finance summary present; payer+patient sections sum exactly once; deposit cash+non-cash=total |
| 6 department-wise review | PASS — ≥2 departments; item sums = stats; both payer and patient sections present |
| 7 correction with evidence preserved | PASS — correction recorded; original extraction value byte-identical after save+restart |
| 8–10 **clearly labelled synthetic** portal paste → parse → save | PASS — `raw_text` byte-exact, `mapping_status=awaiting_sample` (never "verified") |
| 11 server restart + reopen | PASS — portal, corrections, totals, finance, warnings, source conflicts all identical |
| 12–13 duplicate review → approve → undo | PASS — `groups_total ≥ 1`; history `["approve","undo"]`; status `undone`; item count restored |
| 14 rate/crosswalk review | PASS — `production_enabled=false`; unmatched rows visibly pending (`stats.unmatched > 0`); no `calculated` status anywhere |
| 15–18 draft PDF | PASS — CGHS DRAFT banner every page; every department annexure present; printed grand/payer/patient/service figures present; no doubled grand total; `Page X / Y` on all pages; no empty pages |

**Honesty note:** the portal paste is synthetic — no real CGHS portal
sample exists for this project. Nothing here verifies the real CGHS
portal parser; `mapping_status` stays `awaiting_sample` by construction.

Runtime: 205.67 s for the private module (6 tests, 5-parametrized E2E +
1 leak scan).

---

## 4. Railway end-to-end workflow (clearly labelled synthetic only)

`tests/railway_fixture.py` generates a two-page synthetic Railway bill
(page 1 header/summary/departments, page 2 financial summary) with
visible markers on both pages (`SYNTHETIC RAILWAY FIXTURE - NOT A REAL
RAILWAY DOCUMENT`, `SYNTHETIC RAILWAY FINANCE PAGE - …`,
`SYNTHETIC RAILWAY PATIENT`). Extraction of the fixture is
**zero-warning**: computed department totals equal printed totals,
section sums reconcile, deposit/to-pay cash splits add up exactly.

`tests/test_integration_railway.py` (12 tests, all PASS):

* upload → extract → header/sections/finance all correct
  (payer section `250.00`, patient section `750.00`, grand `1,000.00`);
* raw portal text preserved byte-exactly with
  `parse_status=awaiting_sample` — **the CGHS parser never runs on
  Railway text** (empty `fields`/`rows`);
* catalogue import: preview (`will_import=2`, nothing stored) → commit
  (`applied=2`, `ward_multiplier_applied=false`) → re-import reports
  `duplicate=2, applied=0` → conflicting row reports `conflict=1` and is
  never imported ("never auto-resolved" note asserted);
* duplicate approve → undo on a synthetic pair: history
  `["approve","undo"]`, status `undone`, both original rows intact;
* save → **server restart** → reopen: portal, corrections, totals,
  stats, finance identical;
* independent draft PDF: Railway banner on every page, **no `CGHS`
  string, no `CNxxxxx` crosswalk codes, no CGHS banner anywhere**;
* Railway rate match returns `production_enabled=false`,
  `base_rate_column=null`, zero `calculated` items, no CGHS codes.

**Honesty note:** every Railway artefact is synthetic. This is **not**
verification against actual Railway hospital documents, portal or rate
list (none were ever supplied). Railway production calculation remains
disabled.

---

## 5. Cross-scheme isolation (both directions)

* GET isolation: a CGHS claim via the Railway route → 404, and vice
  versa; each scheme's payload carries only its own `portal_paste`
  (asserted by string scan of the whole claim JSON).
* Railway store refuses CGHS data: `rate_mappings` → **400 "CGHS rates
  are never used for Railway"** (empty-catalogue guard, exercised before
  any import); `crosswalk_imports` → **400 "crosswalk imports are
  CGHS-only"**.
* Saving one scheme never modifies the other: list snapshots
  (ids/timestamps/titles) of the other scheme are byte-stable across
  saves in both directions.
* CGHS rate matching is byte-identical before/after a Railway catalogue
  import, and the imported Railway code never appears in the CGHS match
  response.
* Duplicate decisions, corrections and rate state are stored per claim
  per scheme; cross-scheme reads are refused (above).

---

## 6. Rate & ward integrity (§5)

Engine-level rules remain covered by Phase 5's
`tests/test_rate_matching.py` (unchanged, passing): exact multipliers
(general ×1.10 / semi ×1.00 / private ×1.15 from the Semi-Private base),
non-procedure categories refused (`not_applicable`, multiplier `None`),
unconfirmed column blocks production. Phase 9 added an **API-level pin**
(`test_api_rate_matching_never_calculates_with_assumed_column`):

* `BASE_RATE_COLUMN is None`; multipliers exactly
  `{general: 1.10, semi: 1.00, private: 1.15}`;
* for all three wards over HTTP: `production_enabled=false`,
  `base_rate_column=null`, `ward_calculated=0`, every item's
  `calc.status != "calculated"`, `calc.base_rate_column is None`
  — i.e. **no Non-NABH/NABH/Super-Speciality column is ever assumed or
  auto-selected**;
* only approved mappings are eligible for calculation (Phase 5);
  medicines/injections/pharmacy/consumables/investigations/consultations/
  room rent are never multiplied (Phase 5 category sweep);
* Railway: `production_enabled=false` always; no calculated values.

---

## 7. Financial integrity (§6)

* **Round-trip exactness:** finance strings (deposit cash `60.05` +
  non-cash `40.00` = total `100.05`, to-pay `900.45`) survive
  save → reopen unchanged; cash+non-cash=total asserted with `Decimal`.
* **No double-counting:** payer + patient section sums equal
  `sections_sum` exactly; the draft PDF contains every original figure
  and **none** of the doubled variants (`200.10`, `1,400.00`,
  `1,800.90` probes absent).
* **Idempotence:** two reopens return identical totals/finance/
  departments; two preview renders are byte-identical text.
* **Discrepancies preserved:** extraction warnings and
  `finance.normalized.discrepancies` survive save/reopen byte-exactly,
  and the PDF §4b renders the discrepancy detail text.
* Approved merges render once and undo restores originals (Phase 8
  scenarios 7–8 + Phase 9 workflow steps 12–13); real-bill figures are
  never re-derived (printed values rendered verbatim).

---

## 8. PDF integrity (§7)

Phase 8's 16 synthetic + 5 private real-bill PDF scenarios remain
passing (annexures complete, composites not split, approved merges once,
pending duplicates visible, candidates never shown approved, page
numbers + repeated headers, no clipping). Phase 9 added:

* **Rename applied:** the UI action is now **`Finalize Draft PDF`** on
  both scheme screens (`index.html` ×2; `Finalize Claim PDF` appears
  nowhere in the app or UI tests). Copy continues to say the PDF is
  watermarked DRAFT and "not an official government form"; nothing
  implies the draft matches the official portal submission format.
* Railway draft PDF proven independent of CGHS (banner + string scan,
  §4); CGHS draft verified against all five real bills (§3).

**No submission-ready claim status exists anywhere in the product** —
that still requires a real official template + source verification
(blocker, §12).

---

## 9. Security & persistence (§8)

* **Bind:** `DEFAULT_HOST == "127.0.0.1"`; a fresh server binds
  loopback only (asserted).
* **PDFs in memory:** `_handle_extract` source contains `BytesIO` and no
  `open(`/`tempfile`/`.write(`; an empirical before/after file snapshot
  of `data/` + the claim store shows **zero new files** after an upload.
* **Encrypted at rest:** stored claim files are `__gcs_enc == 1`
  envelopes containing no `patient_name` key and no plaintext patient
  value; both schemes decrypt through the API.
* **Scheme-separated storage:** each claim exists only under its own
  `<store>/<scheme>/<claim_id>.json`; no cross-placed files.
* **Persistence:** corrections, duplicate decisions, and decision
  history (`["approve","undo"]`) survive save → reopen exactly.
* **No plaintext patient identifiers** in distributable reports/sources:
  `tests/private/test_integration_cghs_private.py` extracts each real
  bill's patient name from page 1 and scans every `PHASE_*_REPORT.md`,
  `app/**/*.py` and distributable `tests/**/*.py` — 0 hits (this also
  backs the Phase 9 ZIP forbidden-content scan below).
* **Windows DPAPI: UNVERIFIED.** `app/crypto.py` contains the
  ctypes/`CryptUnprotectData` Windows path (code presence pinned by
  `test_windows_dpapi_code_path_present_but_runtime_unverified`), but
  this suite runs on Linux — **Windows key handling has not been
  executed on Windows and is not claimed as verified.**

---

## 10. Usability (§10) — static verification (browser automation unavailable)

* All four nav sections exist (`page-cghs`, `page-railway`,
  `page-saved`, `page-settings`); nav buttons cover exactly those four;
  only `page-cghs` is active on load — never two scheme screens.
* **Saved claim names are neutral:** default titles are
  `CGHS draft` / `Railway draft`; the saved-list row shows `c.title`
  only — patient name and bill number are no longer displayed or used
  as the name (source-asserted).
* Disabled actions explain themselves: `Commit import — pending only`,
  Railway import gated behind a preview with helper text, rate workbench
  hint explains the unconfirmed base-rate column.
* Errors surface (`Save failed`, `Preview failed`, `Finalize failed`
  toasts/feedback); no swallowed exceptions in those paths.
* No placeholder falsely reports success or false state: the stale
  "Department extraction backend is not connected yet" message and the
  stale "PDF renderer … Pending" tag were replaced with accurate copy
  (§11).
* **Limitation:** with no browser automation available, these are static
  source assertions + API-level equivalence — not a live DOM
  interaction test. Stated honestly per test discipline.

---

## 11. Actual fixes applied (demonstrated integration defects only)

All fixes are UI copy/label correctness — **no backend logic changed**
(one comment updated):

1. `Finalize Claim PDF` → **`Finalize Draft PDF`** (CGHS button,
   `index.html:272`; Railway button, `index.html:402`).
2. Default claim title no longer falls back to the **patient name /
   bill number** (both save paths: GCSX save payload and `collect()`),
   now `CGHS draft` / `Railway draft`.
3. Saved-list row label now shows `c.title` instead of
   `patient_name · bill_number` (no patient identifiers in claim names).
4. Stale dept-tab placeholder "Department extraction backend is not
   connected yet." → accurate "No extraction loaded yet — upload a
   hospital PDF to populate this department."
5. Stale Settings tag "PDF renderer … Pending" → "A4 draft renderer
   (fpdf2) · Draft ready".
6. `tests/test_navigation.py` updated to assert the new label (and that
   the old one is gone).
7. `app/server.py` Phase 8 comment updated to the new action name.

Test-development fixes (test code only, no product change): class-body
fixture scoping, PDF-marker check via text extraction (fpdf2 compresses
streams), act-response shape (`decisions`), flat `claim.finance`
shape, Railway catalogue isolation via `GOVCLAIM_RAILWAY_CATALOGUE_PATH`
(Phase 7 pattern), private-test ROOT path, word-order `has_words` for
wrapped kv-grid cells.

---

## 12. Remaining blockers / unverified items (unchanged unless noted)

| Item | Status |
|---|---|
| Semi-Private base-rate column confirmation | **Blocked (user decision)** — production calc stays disabled; nothing assumes a column |
| Real Railway rate list | Blocked — user must supply; import pipeline verified with synthetic CSV only |
| Real Railway portal sample / Railway bill PDFs | Blocked — Railway portal paste stays `awaiting_sample`; workflow verified with clearly labelled synthetic fixtures only |
| Real CGHS portal sample | Blocked — CGHS paste tested with clearly labelled synthetic text; **real parser verification not claimed** |
| Official claim-PDF template | Blocked — no submission-ready output exists; drafts are watermarked DRAFT / format-not-verified |
| Windows DPAPI runtime | **Unverified** — code path present, never executed on Windows |
| Live browser UI interaction | **Not run** — no browser automation available in this environment; static + API verification only |
| Windows packaging / EXE | **Not started** (Phase 10, after review) |

---

## 13. Updated sources (changed in Phase 9)

* `app/static/index.html` — 5 UI fixes (rename, titles, saved list,
  dept placeholder, renderer tag).
* `app/server.py` — comment rename only.
* `tests/test_navigation.py` — rename assertions.
* NEW `tests/railway_fixture.py`, `tests/test_integration_railway.py`,
  `tests/test_integration_integrity.py`,
  `tests/private/test_integration_cghs_private.py`.
* `PHASE_9_REPORT.md` (this file).

No extraction, portal, duplicates, rates, crosswalk, catalogue, money,
crypto, storage or pdfgen source changed in Phase 9.

---

## 14. Test results (actual)

* Focused distributable run (navigation + integrity + railway):
  **33 passed / 0 failed (5.41 s)**.
* Focused private run (CGHS E2E + leak scan): **6 passed / 0 failed
  (205.67 s)**.
* **Complete suite — one run after confirmed fixes:
  246 passed / 0 failed / 0 skipped in 522.97 s (8 min 42 s).**
* Browser-automation suites: none exist; none were run.

---

## 15. Phase 9 release package

* `GovClaim-Studio-Release-Phase9.zip` — distributable manifest =
  Phase 8 (54 entries) + 3 new distributable test files + this report
  = **58 entries**; excludes `tests/private/`, the five patient bill
  PDFs, `PROJECT_INPUT_AUDIT.md`, `output/`, `.git/`.
* ZIP SHA-256:
  `0d19a5e4a302f583def31d9de4e884b6490b87490b5957c491510cb7549bb548`
  (2,100,240 bytes) — sidecar `GovClaim-Studio-Release-Phase9.zip.sha256`.
* Forbidden-content scan of the ZIP: 27 patient-name probes extracted
  from the real bills scanned across all 58 entries (content + paths) —
  **0 hits**; no `private/`, audit, or bill-PDF entries present.

**Stop here and wait for review before starting Phase 10.**
