# PHASE 9.5 — Admin Mode, Rate Governance, Letterhead & Railway Workflow

**Date:** 2026-12-11 (UTC) · **Branch:** `arena/fc407af1-govclaim-studio`
(base `ea595c4` of `main`)
**Status:** Complete — code, tests, documentation and release package
produced. Awaiting review.

ZIP SHA-256: `d1d9831571b44aa6b4cb786d3071fa793b1babe7d0bea826ebba98804afaa427`
(103 entries, 3,144,733 bytes; sidecar
`GovClaim-Studio-Release-Phase9.5.zip.sha256` committed alongside; the
copy of this report inside the ZIP carries the `PENDING-SHA256`
placeholder — Phase 8/9 packaging precedent)

---

## 1. Scope

Phase 9.5 delivered the plan's Sections A–G:

| Section | Deliverable |
|---|---|
| **A** | Admin Mode (no default PIN, PBKDF2, in-memory sessions) + approved master rate overrides |
| **B** | Local rates code books (pass-through / fixed, scheme-isolated, confirm-to-deactivate) |
| **C** | Letterhead & print settings (validated margins, presets, test print, live A4 preview) |
| **D** | Railway 4-step workflow: corrections, voids, approved merges, custom codes, internal final bill — **no portal paste anywhere in the flow** |
| **E–G** | Operator documentation (4 guides), full verification, and the Phase 9.5 release package |

Discipline: focused tests written and run first and iterated until green;
browser automation is unavailable in this environment, so UI behaviour is
verified through static source assertions on `app/static/index.html` plus
API flows that mirror the UI handlers (stated, not papered over); all test
inputs are labelled SYNTHETIC payloads — no patient PDFs, no production
Railway rates, no invented portal data.

## 2. Section A — Admin Mode + rate overrides

* `app/admin.py` — **no default PIN exists anywhere** (a test greps the
  module for `2580`/`default_pin`). First-run setup creates a 4–12 digit
  PIN confirmed twice; only a salted **PBKDF2-HMAC-SHA256** hash is
  persisted (`data/admin_pin.json` / per-user dir when frozen;
  `GOVCLAIM_ADMIN_PBKDF2_ITERS` floor 1000, `GOVCLAIM_ADMIN_PATH`).
  Setup refuses to run twice; PIN change requires the current PIN and
  invalidates every session. Sessions are **in-memory only**
  (idle-lock 900 s via `GOVCLAIM_ADMIN_TIMEOUT`, explicit lock, restart =
  logged out). Wrong PIN → `AdminAuthError` → 403.
* `app/overrides.py` — per-scheme override store
  (`GOVCLAIM_OVERRIDES_PATH`). Add snapshots `original_rates` beside the
  entered value; `pending → approve → locked` (update on an approved row
  → 400 “locked”; revoke keeps history); `effective_override` counts
  approved records only; the catalogue file is never written (SHA-256
  asserted unchanged). **No automatic 5 % / any percentage increase
  exists** — the entered rate is stored verbatim, and a test greps the
  module for `1.05`, `0.05`, `* 1.05`, `5 percent`.
* Every override/local-rate mutation without an active Admin session
  returns `403 {"error": "admin_required"}`; reads stay available.
  API: `GET /api/admin/status` (always `default_pin: null`),
  `POST /api/admin/setup|enable|lock|pin/change`,
  `GET/POST /api/rate-overrides*`.

## 3. Section B — Local rates

* `app/local_rates.py` (`GOVCLAIM_LOCAL_RATES_PATH`) — books **start
  empty** (no seeded example codes). Rate `0` → `pass_through` (source
  rate/amount preserved, difference `0.00`); rate `> 0` → `fixed`
  (`qty × rate` in exact Decimal/paise); negative → `LocalRateError`.
  Every decision keeps `original_source_rate` /
  `original_source_amount` next to `applied_rate`,
  `calculated_amount`, `difference`. History on every change;
  deactivation requires `{confirm: true}` and can be reversed with
  `{confirm: true, activate: true}` (no deletes). CGHS ↔ Railway books
  are strictly isolated (cross-lookup → `found: false`; duplicates
  refused within a scheme only).
* API: `GET /api/local-rates?scheme=&q=`,
  `POST /api/local-rates/add|update|deactivate` (Admin-gated).

## 4. Section C — Letterhead & print

* `app/settings.py` — factory defaults **top 14 / bottom 18 / left 14 /
  right 14 mm** (identical to the Phases 1–9 hard-coded layout);
  presets: Standard `60/20/12/12`, Short `top 45`, Plain `top 15`
  (Short/Plain change only the top and retain the rest). Strict ranges:
  top 10–150, bottom 14–60, left/right 5–60, top+bottom ≤ 257 —
  out-of-range rejected (`LetterheadError` → 400), never clamped.
  Store: `data/settings.json` (`GOVCLAIM_SETTINGS_PATH`).
* API: `GET /api/settings`, `POST /api/settings/letterhead`,
  `POST /api/settings/letterhead/reset`,
  `GET /api/settings/letterhead/test-pdf` (base64).
* `app/pdfgen.py` — margins threaded through `_Doc`; **every** PDF
  (CGHS draft/finalize, Railway draft, internal final bill, annexures,
  test print) honours `load_letterhead()`. The top margin is the
  reserved letterhead area: a test renders a ≥2-page CGHS PDF (40
  synthetic items × 2 departments) and asserts every word on every page
  starts at `top ≥ 55 mm` (with the 60 mm preset) — the area stays blank.

## 5. Section D — Railway workflow (no portal paste)

* **Removal:** the Railway portal textarea, parse/preview/clear controls
  and the railway branch of the parse handler are gone; `portal_raw`
  sent with a Railway claim is ignored (`portal_paste` stays `null`);
  `collect()` sends `portal:''` for Railway while CGHS keeps
  `portal:'portalPaste'`. CGHS ids (`portalPaste`, `parsePaste`, …)
  remain untouched.
* `app/railway_workflow.py` —
  * `make_correction` (reason mandatory; allowed fields + department;
    record keeps `changes[field].original|new`, user, datetime; the
    extraction snapshot is never modified),
  * `make_void` (reason mandatory; row stays in the extraction as
    evidence, excluded from consolidation only),
  * `consolidate` — approved duplicate decisions re-validated against a
    fresh Phase 4 analysis and merged on the ORIGINAL rows (qty/amount
    summed exactly, `rate_difference` flagged), approved manual items
    only, voids excluded, adjustment history keeps every original,
  * `validate_final_railway` — blocking checks (`missing_extraction`,
    `unresolved_duplicate_candidates`, `manual_item_pending`, …),
  * `validate_manual_item` / `add_custom_code` — rate and amount must be
    explicitly entered (400 otherwise: *“no default rate is invented”*),
    `rate 0` = pass-through, `> 0` = fixed, duplicates update one row
    with history.
* `app/pdfgen.py` — `build_final_railway_pdf` /
  `_render_final_railway` + `build_letterhead_test_pdf`. The final PDF
  carries the exact label `FINAL — INTERNAL RAILWAY CONSOLIDATED BILL`,
  `official_format: false`, “No Railway portal paste is required or
  used”, the production-rates caveat, dept-wise annexures (`M…` merged,
  `A…` approved manual rows), financial summary, adjustment history and
  validation notices — and never the draft watermark
  `DRAFT — RAILWAY FORMAT NOT VERIFIED`.
* `app/server.py` — routes: `GET /api/railway/custom-codes`,
  `POST /api/railway/custom-codes/add`,
  `POST /api/railway/workflow/correction|void`,
  `POST /api/claims/railway/{id}/pdf/final-railway`
  (400/409 with `blocking[]`, or 200 with label, totals, counts,
  notices, `pdf_base64`); railway-fields guard rejects `railway_*` keys
  on CGHS saves; draft PDFs render with `margins=load_letterhead()`.
* `app/models.py` — `ClaimDocument` + `railway_manual_items`,
  `railway_corrections`, `railway_voids` (Railway-only; CGHS save with
  these keys → 400).
* **UI** (`app/static/index.html`) — Railway page: 4-step workflow
  (Hospital Bill → Department Review → Codes & Corrections → Final
  Bill), `rwCodesCard` add-item form (client validation + custom-code
  save), dept-table Correct/Void delegation, `rwCorrHistory`,
  `rwFinalBillBtn` → blocking reasons or blob-opened PDF +
  `rwConsolidatedTotal`; Settings page: Admin card, Rate overrides
  card, Local rates card, Letterhead card with live A4 preview. The
  Admin token lives in a JS variable only (never localStorage). All
  `<script>` blocks pass `node --check`.

## 6. Defects found and fixed in this phase

1. **`build_claim` str()-coerced structured `patient.evidence`** on a
   re-save of a loaded claim → the final-ball PDF crashed with
   `'str' object has no attribute 'get'`. Fixed: scalars are still
   string-coerced, `dict`/`list` values travel as-is; `_patient_bill_sections`
   additionally guards against legacy str-coerced evidence.
2. **Two leftover `rwPortalPaste` references** in `openClaim`/`collect`
   (dead element lookups after the portal removal) — removed; static
   grep now 0 for `rwPortal*` while CGHS portal ids remain.
3. **Local-rate deactivate route** now honours `{activate: true}` for
   reactivation (single confirmed route both directions).
4. **`tests/private/test_preservation_private.py`** gained the same
   skip-when-source-absent guard the sibling tests already had
   (`PROJECT_INPUT_AUDIT.md` is workspace-only; it must skip, not fail,
   in any checkout without it).
5. Test-side adaptations to PDF wrapping: phrase assertions use
   wrap-normalised text (`" ".join(split())`) because kv-grid cells and
   table cells wrap mid-phrase — no product behaviour changed.
6. `tests/input_manifest.sha256` re-pinned for `README.md` after the
   planned README expansion (the preservation test pins the
   distributable inputs' digests; the starter HTML and source-PDF
   digests are untouched).

## 7. Test inventory

New distributable modules (23 focused tests, numbered 1–19 across the
sections):

| File | Tests | Covers |
|---|---|---|
| `tests/test_admin_session.py` | 2 | t1 PIN setup/verify/change/lock-timeout + API flow |
| `tests/test_admin_rate_overrides.py` | 3 | t2–4 403 in normal mode, original snapshot + lock + no auto-5 % |
| `tests/test_local_rates.py` | 3 | t5–7 pass-through, fixed Decimal math, CGHS↔Railway isolation |
| `tests/test_letterhead_settings.py` | 2 | t8 save/reload/reset/presets/rejects, t9 ≥55 mm reserved area |
| `tests/test_railway_workflow_ui.py` | 4 | t10 railway screen has no portal step; CGHS unchanged; settings cards |
| `tests/test_railway_final_bill.py` | 3 | t11, 17, 18 direct-from-PDF bill, approved inputs only, no double-count |
| `tests/test_railway_corrections.py` | 5 | t12–16 corrections, void, merge-on-approval, custom codes, round-trip |
| `tests/test_cghs_unchanged.py` | 1 | t19 CGHS portal flow intact; Railway ignores `portal_raw` |

Updated for Section D: `tests/test_claim_pdf.py`,
`tests/test_portal_workflow.py`, `tests/test_railway_workflow.py`,
`tests/test_integration_railway.py` (portal-raw → ignored; restart keeps
`portal_paste: null`; cross-scheme paste isolation), 
`tests/test_screen_separation.py` (Railway has no portal control pair),
`tests/private/test_preservation_private.py` (skip guard).

**Results (this workspace, `.venv` Python):**

* Focused Phase 9.5 + rewritten modules: **56 passed / 0 failed
  (6.87 s)**.
* **Complete suite — final run: 220 passed / 0 failed / 49 skipped in
  34.08 s.** All 49 skips are `tests/private/` (the five patient bill
  PDFs and `PROJECT_INPUT_AUDIT.md` are workspace-only and absent here;
  they skip with an explicit reason, never counted as passes).
* Suite history: Phase 9 reported 246 passed (+2 skipped) *in a
  workspace containing the private sources*; the distributable baseline
  197 → **220 (+23 new focused tests)**.
* Browser-automation suites: none exist; none were run. UI verified by
  static assertions + API flows (5 `<script>` blocks `node --check`
  clean).

## 8. Documentation

Four operator guides added (plus this report):

* `README.md` — expanded from a stub: product overview, run/test
  instructions, documentation index, runtime-state notes.
* `ADMIN_AND_SETTINGS_GUIDE.md` — Admin PIN lifecycle, gating table,
  letterhead defaults/presets/ranges, env vars.
* `RATE_OVERRIDES_GUIDE.md` — override lifecycle with original
  snapshots, local-rate semantics, isolation, confirm-to-deactivate.
* `RAILWAY_WORKFLOW_GUIDE.md` — 4-step flow, correction/void/merge/
  custom-code contracts, final-bill blocking rules and PDF contents.

## 9. Phase 9.5 release package

* `GovClaim-Studio-Release-Phase9.5.zip` — **103 entries,
  3,144,733 bytes**. Manifest = the tracked distributable tree at commit
  time minus `tests/private/` (app sources incl. the 5 new Phase 9.5
  modules, static UI, `data/catalogue/cghs_rates.json`, requirements,
  `packaging/windows`, `tools`, `.github` workflow, `tests/` incl. the
  8 new focused modules, prior phase reports, the four guides, this
  report) — i.e. Phase 9's manifest convention extended with everything
  distributable that landed since. Excluded: `tests/private/` (11
  files), the five patient bill PDFs, `PROJECT_INPUT_AUDIT.md`,
  `output/`, `.git/`, `.venv/`, `__pycache__`, `data/*.json` runtime
  stores (`admin_pin` / `settings` / `rate_overrides` / `local_rates` /
  `railway_custom_codes`), and the ZIP itself.
* ZIP SHA-256: `d1d9831571b44aa6b4cb786d3071fa793b1babe7d0bea826ebba98804afaa427` (3,144,733 bytes) — sidecar
  `GovClaim-Studio-Release-Phase9.5.zip.sha256` committed alongside.
* Forbidden-content scan (performed on the final ZIP):
  * entry paths: 0 matches for `tests/private`, `PROJECT_INPUT_AUDIT`,
    patient bill filenames (`35394.pdf`, `39538(1).pdf`, `43252.pdf`,
    `43514.pdf`, `44061.pdf`), runtime `data/*.json` stores,
    `__pycache__`, `.venv`;
  * content probes: the only occurrences of those tokens are exclusion
    rules in `.gitignore` and references inside the phase reports (the
    same documents Phase 9 shipped) — no private file is present as an
    entry or as embedded content;
  * the tracked `data/catalogue/cghs_rates.json` (676,399 bytes) is
    intentionally included — it is the official source catalogue, not
    runtime state.
  (The Phase 9 27-patient-name probe scan could not be reproduced here
  — the real bills are absent from this workspace; recorded honestly
  rather than claimed.)

## 10. Known blockers (unchanged)

Base-rate column (Semi-Private production rates unconfirmed — the final
bill states this and performs no production rate calculation), Railway
catalogue/sample inputs, Railway portal sample (n/a — the flow no longer
has a portal), CGHS portal-paste sample, final official template
(none exists — `official_format: false`), browser automation.

---

**Stop here and wait for review before starting any further phase.**
