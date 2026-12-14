# PHASE 6 — CGHS Hospital-to-Catalogue Procedure Crosswalk

**Status:** COMPLETE — reviewed, tested, packaged.
**Branch:** `arena/188bdcde-govclaim-studio` (built on Phase 5, commit `42a9f39`).
**Date:** 2026-12-11.

> **Production calculations remain DISABLED.** The Semi-Private
> procedure base-rate column is still unconfirmed
> (`base_rate_column = null`). Every approval, import and export in this
> phase records *mappings*, never computed money: all calculation
> surfaces keep returning `pending_confirmation` with the three
> catalogue rates as reference values only.

---

## 1. Objective and delivered scope

Phase 5 proved that hospital numeric tariff codes (`46221`,
`3012400`) do not overlap the letter-prefixed CGHS catalogue codes
(`CC014`) — 0 exact-code and 0 exact-description hits on the five real
bills, leaving 556 unmatched procedures. Phase 6 adds the controlled
crosswalk workflow that closes that gap **by explicit human decision
only**.

| Area | Delivered |
|---|---|
| `app/rates.py` (extended) | `search_catalogue`, `parse_crosswalk_csv`, `build_import_preview`, `apply_import_rows`, `export_mappings_csv`, `crosswalk_coverage`; per-item conflict flags (`multi_candidate`, `match_conflict`, `shared_code`, `stale_code`); `match_extraction` now returns `coverage` + full mapping records |
| `app/models.py` | `ClaimDocument.crosswalk_imports` — batch import audit log (source, date, summary) |
| `app/server.py` | `POST /api/crosswalk/search`; `POST /api/claims/<scheme>/<id>/crosswalk/import` (two-step preview→commit); `POST /api/claims/<scheme>/<id>/crosswalk/export`; rates endpoint gained `via: match\|crosswalk`, required reason for crosswalk approvals, revise-with-version, full Phase 6 record fields |
| `app/static/index.html` | **CGHS Procedure Crosswalk workbench** card (hospital list + catalogue search + compare + decide + import/export); coverage tags on the rate card; "Open crosswalk" from any procedure row; draft-review integration |
| `app/static/crosswalk_template.csv` | Documented CSV template (served at `/static/crosswalk_template.csv`) |
| Tests | `tests/test_crosswalk.py` (19 synthetic) + `tests/private/test_crosswalk_private.py` (5 real-bill) |

Exclusions honored: no ±5% rules, no New/Fresh Empanelment rules, no
final claim PDF, no automatic rate approval, no automatic duplicate
merging, no Railway calculations using CGHS data, no unrelated modules.

## 2. Crosswalk data model

Every mapping (stored inside the encrypted claim as
`rate_mappings[]`) preserves, per item:

| Group | Fields |
|---|---|
| Hospital source | `hospital_description` (verbatim), `hospital_code` (tariff), `department`, `payer_group`, `item_ref` (dept/item indices, SL, source page), `bill_reference` {claim_id, source_file} |
| Catalogue target | `catalogue_code`, `catalogue_description` (exact), `catalogue_rates` — all three original columns (`rate_non_nabh`, `rate_nabh`, `rate_super_speciality`) snapshotted at decision time, `catalogue_speciality` |
| Decision | `method` (`exact_code` / `exact_description` / `normalized_description` / `approved_alias` / `similarity` / `crosswalk_manual` / `crosswalk_import`), `evidence` (match evidence + `via` + import provenance), `reason`, `status` (`pending` / `approved` / `rejected`), `approved_at`, `decided_at`, `approved_by` |
| Audit | `mapping_id`, `version` (starts 1, incremented on revise/import update), `history[]` (approve / revise / reject / import events with timestamps, actor, notes, previous code/version) |

The original hospital description and the catalogue description are
stored as independent strings — neither ever rewrites the other.

## 3. Manual mapping workbench

New card on the CGHS review screen, "CGHS Procedure Crosswalk":

1. **Search hospital procedures** — filter box over description /
   tariff code (left pane lists every classified procedure with its
   status tag: approved / pending / rejected / unmapped / awaiting
   review, plus conflict flags).
2. **Search all 1,998 catalogue records** — right pane: query by code
   (exact → prefix → substring), description (prefix → substring →
   normalized), then speciality; speciality dropdown filter (59
   specialities); results show code, description, speciality and all
   three rates.
3. **Compare** — selected hospital block (original description, tariff,
   department, payer, SL/page, billed amount, classification, match
   method) side by side with the selected catalogue entry (code,
   description, speciality, provenance page, three rates).
4. **Three original rates** shown for every candidate and every
   selected entry — labelled "suggestion — NOT approved until you
   approve" until an explicit approval exists.
5. **Approve manually** — requires a selected catalogue entry **and**
   a non-empty reason (enforced server-side for `via: crosswalk`).
6. **Reject** — recorded with history; reversible only by a later
   explicit approval.
7. **Keep unmapped** — the default state; no action creates no entry.
8. **Reopen and revise** — approving a *different* code on an
   already-approved mapping is a `revise` event: version increments,
   previous code and version are kept in history. Re-approving the
   *same* code is refused (409) so history never contains no-ops.

Similarity matches appear only as suggestion chips (with %), clickable
to preselect — never applied automatically. The rate table's
"Open crosswalk" button jumps straight to the workbench with that row
selected.

## 4. Mapping safeguards

* **Amounts/rates never prove identity** — no code path compares
  billed amounts or rates; the decision record captures the reason the
  *user* gives (tested: original amounts stay byte-identical after
  mapping).
* **Common words never map** — nothing maps automatically at all;
  approval always requires an explicit endpoint call with a selected
  code (and a reason, via the workbench).
* **Non-procedures cannot be mapped** — the rates endpoint returns 404
  for any row not classified as a Procedure; imports resolve only
  against procedure rows.
* **No procedure merging** — one entry per hospital row; each source
  identity keeps its own `mapping_id`, description and history.
* **No silent overwrite** — an approved mapping is never replaced by
  import (conflict + skip); changing an approval is an explicit
  `revise` action with history.
* **Conflicts flagged** — per-item flags: `match_conflict` (tiers
  disagree), `multi_candidate` (>1 candidate), `shared_code` (≥2
  hospital items on one CGHS code → relationship review),
  `stale_code` (approved code no longer among current candidates).
  All appear in the workbench and in `coverage.conflicting`.
* **One item → multiple CGHS codes** — impossible to persist (single
  entry per row); ambiguity lives at candidate stage and requires
  explicit review (conflict rows show every candidate, none chosen).
* **Multiple items → one CGHS code** — allowed but always flagged
  `shared_code`; each source identity preserved (tested).
* **Unknown/missing hospital codes** — description rows with no code
  still resolve by description; unresolvable rows import as `invalid`
  and stay unmapped until reviewed.

## 5. CSV crosswalk import and export

Template: `app/static/crosswalk_template.csv` (downloadable from the
workbench). Columns:

```
hospital_description,hospital_code,department,payer_group,bill_reference,catalogue_code,reason
```

Required: `hospital_description`, `catalogue_code`. The template ships
with one clearly-marked `EXAMPLE` row that resolves to no real item —
importing the template as-is is harmless (0 rows applied; tested).

**Import is two-step:**
1. `commit: false` → **preview**: per-row resolution (normalized
   description, disambiguated by `hospital_code` / `department`),
   catalogue validation, status (`ok` / `invalid` / `conflict` /
   `duplicate`) and action (`will_create` / `will_update` /
   `will_skip`) with human-readable issues + summary counts. Nothing
   is stored.
2. `commit: true` → re-validates and stores valid rows as
   **`status: pending`** — *an import never approves anything*.
   Skips: unknown items, invalid codes, conflicting duplicates, rows
   colliding with existing approved/rejected mappings, exact
   duplicates. Every applied entry carries
   `import {source, at, csv_row}` and an `import` history event; the
   batch is logged in `claim.crosswalk_imports` (source, date,
   summary, applied/skipped).

**Export**: `status_filter` `approved` (default — the
production-relevant set), `pending`, `rejected` or `all`; CSV includes
the mapping id, all hospital fields, catalogue code/description, all
three rates, speciality, method, status, version, reason, decided-at
and history event count.

## 6. Rate calculation restrictions (unchanged)

* General ×1.10, Semi-Private ×1.00, Private ×1.15 — applied only to
  an **approved procedure mapping** on the selected Semi-Private base
  rate; never to medicines, injections, pharmacy, consumables,
  investigations, consultations or room rent.
* `BASE_RATE_COLUMN` remains `None`. After a crosswalk approval the
  calculation status is still `pending_confirmation` with all three
  catalogue rates as reference and `ward_adjusted_rate = null`
  (tested end-to-end). No column is ever selected automatically.
* No ±5% guideline, no New/Fresh Empanelment rules exist anywhere.

## 7. UI integration (CGHS review screen)

Rate card toolbar now reports: procedures · fuzzy candidates ·
unmatched · approved · **unmapped · conflicting** (from `coverage`).
The workbench header shows the full coverage line:

**total procedure candidates · approved crosswalk mappings · unmapped
procedures · rejected candidates · conflicting mappings · pending
manual reviews**

Approved mappings render green with code + version; suggestions render
blue with "suggestion" labels; pending imports render amber "needs
approval" — approved and suggested can never be confused. Every
procedure row has "Open crosswalk". Original bill amounts and portal
values are untouched (tested: full-extraction equality after import +
approval).

## 8. Railway separation

All three crosswalk endpoints (import, export, rates decisions) return
409 on Railway claims; Railway claims refuse `crosswalk_imports` and
CGHS `rate_mappings` at save; `/api/rates/match` for Railway still
returns `pending_catalogue` with zero items; the Railway catalogue
store stays empty (0 records); the Railway page keeps its own
pending-status card. The catalogue search endpoint serves the CGHS
store only.

## 9. Tests — exact results

**Full suite: 177 passed / 0 failed / 0 skipped (145.23 s)**
(138 distributable + 39 private; Phases 1–5 tests untouched and green).

| File | Tests | Result |
|---|---:|---|
| `tests/test_crosswalk.py` (synthetic, clearly labelled) | 19 | 19 passed (2.98 s) |
| `tests/private/test_crosswalk_private.py` (five real bills, neutral labels) | 5 | 5 passed |

Mandated 14-scenario mapping:

| # | Scenario | Test(s) |
|---|---|---|
| 1 | Exact hospital-to-CGHS lookup | `test_exact_crosswalk_lookup`, `test_search_unit`, `test_real_lookup_and_manual_workflow` |
| 2 | Manually approved mapping | `test_manual_approval_full_record` (all model fields asserted) |
| 3 | Rejected candidate | `test_rejected_candidate` |
| 4 | Unmapped item has no rate | `test_unmapped_item_has_no_rate`, `test_real_csv_import_stays_pending_until_approved` |
| 5 | Invalid CGHS code rejection | `test_invalid_code_rejected` (API 409/400 + import invalid) |
| 6 | Conflicting mapping detection | `test_conflicting_mappings_flagged` (shared code + approved-never-overwritten), `test_conflicting_tiers_flagged_multi` |
| 7 | Multiple candidates requiring review | `test_multiple_candidates_require_review`, `test_conflicting_tiers_flagged_multi` |
| 8 | Duplicate crosswalk import | `test_duplicate_import_detected` |
| 9 | CSV preview and validation | `test_csv_preview_and_validation`, `test_csv_template_parses`, `test_apply_import_rows_unit`, `test_template_csv_against_real_bill` |
| 10 | History through save and reopen | `test_history_survives_revise_reopen` (approve → revise → reopen → roundtrip), `test_real_lookup_and_manual_workflow` |
| 11 | Encrypted crosswalk storage | `test_encrypted_crosswalk_storage`, `test_encrypted_storage_and_isolation_real` |
| 12 | Original hospital amounts unchanged | `test_original_amounts_unchanged`, `test_real_lookup_and_manual_workflow` |
| 13 | CGHS/Railway isolation | `test_cghs_railway_isolation`, `test_encrypted_storage_and_isolation_real` |
| 14 | Base-rate column unconfirmed / production disabled | `test_production_disabled_after_approval` (after approval!) |

Plus `test_export_csv_unit` (export contents) and duplicate-import
idempotency. No patient names, dates of birth, addresses or
individual-linked amounts appear in any distributable test.

## 10. Mapping coverage statistics (five real bills, neutral labels)

Computed by the deterministic engine **with no mappings at all** —
zero approvals invented:

| Metric | BILL_1 | BILL_2 | BILL_3 | BILL_4 | BILL_5 | Total |
|---|---:|---:|---:|---:|---:|---:|
| Procedure candidates (total) | 115 | 70 | 62 | 131 | 187 | **565** |
| Approved crosswalk mappings | 0 | 0 | 0 | 0 | 0 | **0** |
| Unmapped procedures (no suggestion) | 114 | 68 | 61 | 130 | 183 | **556** |
| Rejected candidates | 0 | 0 | 0 | 0 | 0 | **0** |
| Conflicting mappings | 0 | 0 | 0 | 0 | 0 | **0** |
| Pending (imported, awaiting approval) | 0 | 0 | 0 | 0 | 0 | **0** |
| Pending manual review | 115 | 70 | 62 | 131 | 187 | **565** |

Supporting Phase 5 match distribution (unchanged): 9 similarity
candidates (Ryles Tube ×4, Lumbar Puncture ×2, Urinary Catheterisation,
Tracheostomy, +1), 556 unmatched, 0 exact-code, 0 exact-description.

Workflow tests performed explicit approvals/revisions on *separate
test claims* to exercise the audit trail; those decisions are user
actions in test code and are deliberately **not** reflected in the
coverage table above.

## 11. Deliverables

- `PHASE_6_REPORT.md` (this file)
- Updated source: `app/rates.py`, `app/models.py`, `app/server.py`,
  `app/static/index.html`
- `app/static/crosswalk_template.csv` (CSV crosswalk template)
- `tests/test_crosswalk.py`, `tests/private/test_crosswalk_private.py`
- `GovClaim-Studio-Release-Phase6.zip` + `…zip.sha256`
  (SHA-256 sidecar; patient PDFs and `PROJECT_INPUT_AUDIT.md` excluded)

## 12. Blockers carried forward

1. **Semi-Private base-rate column** (user decision) — production
   calculation stays disabled; the crosswalk supplies approved
   mappings but never a computed amount.
2. **Crosswalk adoption** — 556 procedures await human mapping; the
   workbench + CSV pipeline is the instrument, coverage rises only as
   mappings are reviewed (never automatically).
3. **Railway catalogue** (input) — still pending; isolation tested.
4. **Portal-paste sample** (Phase 3 §5) — unchanged.

## 13. Git history disclosure (carried forward)

The five patient bill PDFs and `PROJECT_INPUT_AUDIT.md` exist in
pushed Git history via merges `56c88a9` and `296f752`. Remediation was
reported in Phase 2.1/3 (forward-only; no history rewrite performed,
per instructions). This phase adds no patient files to the repository.

---

**Phase 6 reported complete. Stopping here — Phase 7 will not begin
without review.**
