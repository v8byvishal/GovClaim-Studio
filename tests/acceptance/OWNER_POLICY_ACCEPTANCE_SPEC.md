# Owner-approved billing policy — acceptance test design

**Status:** owner decisions recorded; requirements approved for future design, **not implemented**. This document specifies future tests; it does not add executable tests or authorize application-code changes.  
**Historical audit/review reference:** 2026-12-11 (UTC).  
**Documentation correction content refresh (sandbox clock):** `2026-12-16T12:16:29Z` UTC / `2026-12-16T17:46:29+05:30` IST.  
**Local application source baseline assessed:** `8a593f21aecc1c0c19af92b4580688d7a09f467e`.  
**Scope:** owner identity/startup, CGHS/Railway two-part billing, manual differing-rate consolidation, and safe Railway automatic consolidation.

## 1. Owner decisions (authoritative for future implementation)

### 1.1 Differing-rate manual consolidation

- **Never auto-consolidate records with differing source rates.** Such candidates must stay in manual review.
- Manual consolidation is permitted only after the underlying billing identity is confirmed and an authenticated **Owner · Admin** explicitly approves it. Different department, payer group, unit, strength, formulation, or pack that defines a separate billing identity blocks merging.
- Preserve every original source row, source reference/page, quantity, unit, source rate and source amount as child evidence.
- Consolidated quantity is the exact Decimal sum of source quantities. Consolidated amount is the exact sum of actual source amounts in integer paise; do **not** derive it from a representative, simple-average, weighted-average, or recomputed rate × total quantity.
- The merged result must display the exact phrase **`Multiple Source Rates — See Details`**. It must not present an invented/average rate. The full child-row breakdown must be available in the review and final bill detail.
- Undo restores the original rows as the effective bill lines while retaining the merge/undo audit event. Save/revision history must retain both the original and the decision state.
- Missing/unparseable amounts cannot be silently replaced. Keep the result unpriced/pending or blocked until the source totals can be stated honestly.

### 1.2 Railway automatic quantity consolidation

This is the only automatic consolidation path approved by the current owner decision; do not generalize it to CGHS. Auto-consolidation is allowed only for a deterministic safe match **within one active Railway bill**. Every condition below must pass:

1. Same **approved Railway code**; never a CGHS code or mapping.
2. Same compatible normalized description under a deterministic normalizer; fuzzy similarity alone is never enough.
3. Same department and payer group.
4. Same unit.
5. Same strength, formulation and pack wherever those attributes apply; applicable identity evidence must be present and compatible.
6. Same normalized source rate and same verified currency.
7. Same active claim/bill; never compare or consolidate across saved bills.

When eligible, sum source quantities and actual source amounts exactly; retain the common source rate, all original rows/references/pages, the audit record, and undo. Display the consolidated row in the final Railway bill and preserve its child breakdown in details. If any condition conflicts or cannot be verified, do not auto-merge; leave the rows separate for manual review. A rate conflict remains eligible for manual Policy 1 review only when identity is confirmed and the Owner · Admin explicitly approves.

**Fail-closed note:** the current extracted item/consolidation records do not expose a distinct per-row currency field. Future automatic matching must not assume currency equivalence from similar numeric strings. It must use verified source/bill currency evidence (or an explicitly approved, tested INR source contract); otherwise auto-consolidation is disabled for those rows.

### 1.3 Owner identity, startup and billing outputs

- Permanent shell identity: **Vishal Chauhan** / **OWNER · ADMIN**. It is application/release metadata, separate from patient, hospital and claim data, and cannot be altered through normal UI, APIs, imports, backups/restores, claim edits, Settings or Admin Mode. An authorized application update is the only identity-change path.
- Keep the existing owner-created private PIN model; do **not** add a hardcoded/default PIN. Owner identity display is not authentication by itself.
- Add a short, subtle, local animated startup screen with direct transition to the billing workspace, no external assets/API dependency, reduced-motion support, and no replay during in-app navigation.
- Preserve the distinct two-part billing sources. CGHS main bill rows come from portal paste → Load Into Bill; the hospital PDF supplies pharmacy/consumables detail and reconciliation. Railway main bill rows come from the hospital PDF, with automatic pharmacy/consumables extraction and only the safe exact quantity consolidation above. Both outputs should use the familiar **HFOS Final - Bill** layout; this is not a claim of official-form parity or submission readiness.

## 2. Existing source behavior versus approved future requirement

| Area | Existing source observation | Owner-approved target / gap |
|---|---|---|
| Manual differing-rate review | The shared duplicate flow already requires explicit approval, retains source rows/rates/amounts, sums quantities and actual amounts, and supports undo. Railway's current rate label is `Multiple source rates — see item details`, not the exact required wording. The claim decision is stamped `user`; no owner-only authorization check was found. | Keep manual differing-rate consolidation only for confirmed identity and authenticated Owner · Admin approval; change the visible label to `Multiple Source Rates — See Details`; retain the child breakdown and revision/undo audit; never compute an average or rate × total quantity. |
| Automatic conflicting-rate merge | No automatic merge path exists today; current candidate decisions are manual. | Remain prohibited, including in the new Railway automatic path. Conflicting-rate rows must remain manual-review candidates. |
| Railway automatic exact merge | `app/railway_workflow.py::consolidate()` uses approved duplicate decisions; `validate_final_railway()` blocks unresolved groups. No source-driven automatic quantity consolidation was found. | Add the owner-approved safe exact match gate with every eligibility field above; automatic quantity/amount totals are source sums, not rate recalculations. |
| Railway currency | No explicit row currency attribute was found in the reviewed extraction/consolidation schema. | Require verified currency evidence; fail closed if absent or conflicting. |
| Owner identity and startup | The UI shows GovClaim Studio/GC; no named application owner metadata or splash exists. `prefers-reduced-motion` is general CSS. Admin PIN setup is owner-created and has no default. | Add immutable release-owned owner identity and one-time offline startup; preserve no-default-PIN behavior. |
| Two-part outputs | CGHS portal rows and hospital-PDF department rows are separate; Railway is PDF-driven; `app/hfos_bill.py` renders `Final - Bill` for both with annexure no-double-count rules. | Validate full source workflow, exact familiar layout and reconciliation in browser/private-source evidence; retain internal/non-official status unless an authorized official template is separately established. |

## 3. Proposed acceptance cases (21; design only)

Suggested future executable module: `tests/acceptance/test_owner_policy_acceptance.py`. **No tests in this list were added or run in this documentation update.** Each case must use synthetic data and isolated storage by default. Private hospital PDFs, if required, remain in the approved private test channel and must not be copied into public fixtures.

| # | Exact future test name | Required assertions |
|---:|---|---|
| 1 | `test_owner_identity_is_release_owned_and_rendered_separately` | Shell renders the exact two-line identity; patient/hospital/claim values cannot supply or replace it; claim model has no owner field. |
| 2 | `test_ordinary_claim_settings_admin_import_backup_restore_writes_cannot_change_owner_identity` | Spoofed owner keys and ordinary settings/Admin/import/export/claim operations cannot mutate identity. Any future restore path cannot import it. Only an authorized application update may change it. |
| 3 | `test_owner_admin_authentication_has_no_hardcoded_default_pin` | Fresh setup requires owner-chosen PIN; no default/fallback PIN exists; identity display does not unlock Owner · Admin actions. |
| 4 | `test_startup_is_local_brief_offline_and_transitions_to_billing_workspace` | Local assets only, no API/network wait, short subtle handoff within the approved 1–2 second budget, billing workspace directly follows. |
| 5 | `test_startup_respects_reduced_motion_and_does_not_replay_on_navigation` | Reduced-motion mode suppresses/shortens animation and in-app page navigation never replays startup. |
| 6 | `test_cghs_workspace_has_required_patient_fields_and_complete_bill_columns` | Required patient/admission fields and the intended main-bill columns, including Unit, are visible and separate from owner identity. |
| 7 | `test_cghs_portal_load_into_bill_copies_only_pasted_source_rows` | Parse → Load Into Bill transfers only portal-origin rows and exact source values; unknown descriptions, rates and amounts stay blank/pending; hospital PDF rows do not leak into the main table. |
| 8 | `test_cghs_hospital_pdf_breakup_preserves_pharmacy_consumable_source_evidence` | Each source row/department retains code, full description and strength/form evidence, HSN/reference, quantity/unit, raw and parsed rates/amounts, raw text and page; uncertain rows are not dropped. |
| 9 | `test_unclassified_rows_remain_visible_and_reviewable` | Unknown department/classification remains in the review UI with a reason/state; it cannot silently disappear or be treated as confirmed. |
| 10 | `test_cghs_two_part_sources_reconcile_once_in_hfos_final_bill` | Portal main rows and hospital-PDF annexures remain separate; supported summary rows reconcile; annexure amounts are not counted twice; output is HFOS Final - Bill style and remains non-official unless independently verified. |
| 11 | `test_merge_identity_gates_block_distinct_department_payer_unit_strength_form_or_pack` | Same name does not override a different billing identity; differences in department, payer, unit, strength, formulation or pack block manual and automatic merging where applicable. Missing or unverifiable identity evidence is not “confirmed” and also blocks a manual merge. Test forged API decisions too. |
| 12 | `test_manual_multi_rate_merge_requires_confirmed_identity_and_owner_approval` | Same product identity with differing source rates is not auto-merged; an authenticated Owner · Admin approval is required; ordinary unauthenticated approval is refused; identity conflicts remain blocked. |
| 13 | `test_manual_multi_rate_merge_sums_source_amounts_and_never_computes_average_rate` | Synthetic source rows (for example qty 1/rate 10.00/amount 9.50 and qty 3/rate 20.00/amount 57.00) yield qty 4 and amount 66.50 from source sums, not 60.00 from simple average × quantity. Show exact `Multiple Source Rates — See Details`; preserve every child's original quantity, rate, amount, reference and full detail in review/final-bill detail; no average/representative rate or rate × combined quantity. |
| 14 | `test_manual_multi_rate_merge_undo_and_revision_preserve_all_child_rows` | Undo restores originals as effective rows; merge and undo remain in history; save/reopen/revision retains original child breakdown, quantities, rates and amounts. |
| 15 | `test_railway_auto_consolidates_only_approved_exact_same_rate_rows_in_active_bill` | With the same approved Railway code, compatible normalized description under a deterministic normalizer, same department/payer/unit/applicable strength-form-pack, exact source rate, verified same currency and same active claim, auto-sum quantities and actual source amounts; preserve rate, references, source rows and audit; undo works. |
| 16 | `test_railway_auto_merge_fails_closed_for_identity_mismatches` | Parameterize different/unapproved code, incompatible description, department, payer group, unit, strength, formulation, pack, a different active bill, or missing applicable identity evidence; no auto merge, no mutation; route candidates to review or block when identity differs. |
| 17 | `test_railway_auto_merge_fails_closed_for_rate_currency_or_missing_currency_evidence` | Different rates/currency, unknown currency, missing source rate, or unparseable source amount never auto-merge. Do not calculate from quantity × rate to fill a missing amount. |
| 18 | `test_railway_rate_conflict_stays_manual_review_and_uses_policy_one_only_after_owner_approval` | Differing-rate Railway candidates remain unmerged automatically; if identity is confirmed, only an authenticated Owner · Admin may use the manual Policy 1 flow; child amounts/rates remain intact and display the exact multiple-rate label. |
| 19 | `test_railway_never_uses_cghs_codes_mappings_or_rates_and_reconciles_hfos_final_bill_once` | The Railway flow rejects/ignores CGHS catalogue/mapping/portal data; PDF main rows and pharmacy/consumable detail use Railway sources; final output is HFOS Final - Bill style, source rows reconcile once, and automatic merges remain within the active claim. |
| 20 | `test_corrections_and_revisions_preserve_original_sources_and_merge_history` | Corrected/voided rows, merge decisions, undo and claim revisions survive save/reopen; no source row or source amount is overwritten. |
| 21 | `test_progress_indicators_report_required_work_areas_and_attention_states` | Procedures, investigations, ward charges, pharmacy/consumable subtypes, duplicate review, reconciliation and final-PDF attention reflect actual workflow state, including mismatch/blocking states. This does not change the separate unresolved A–M Group H selection/bulk probe. |

## 4. Existing evidence and unresolved limits

Recorded prior runs (not rerun for this update):

- Existing project suite excluding `tests/acceptance/`: **361 passed, 49 skipped, 0 failed** (43.09 s; mixed suite, not unit-only).
- Synthetic A–M suite: **21 passed, 1 failed, 22 total** (12.24 s). Failure: `tests/acceptance/test_adversarial_a_m.py::test_h_bill_workspace_exposes_real_row_selection_and_bulk_action`. It is a **static MISSING / UNVERIFIED** probe for checkbox/selection-scoped bulk action. Dynamic runtime controls are not ruled out; this is not a confirmed runtime defect and not a progress-reporting test.
- Private selection: **1 passed, 49 skipped** (1.34 s); five required private PDFs and `PROJECT_INPUT_AUDIT.md` were absent, so no private-PDF regression ran.
- Focused J/K: **2 passed, 20 deselected** (1.79 s), a non-additive subset of A–M.
- Browser E2E: **NOT RUN**. Exact-HEAD Windows package: **NOT RUN**. Official-form/visual parity: **NOT ESTABLISHED**. Live CGHS portal contract and production Railway base-rate/currency source are unverified.
- No test in this policy specification was executed. The existing `tests/test_duplicates.py::test_different_rates_preserved_and_flagged` verifies manual merging with different rates and per-row financial preservation, but not authenticated owner-only approval, the exact new display label, policy-specific undo/revision flow, or automatic Railway matching. Existing `tests/test_railway_corrections.py::test_railway_duplicates_merge_only_when_approved` verifies manual approval, not automatic consolidation.

Group H remains unresolved and must remain separately reported. Do not edit or weaken the old A–M probe to make the historical count green. New tests should be added and run only after explicit application-implementation approval and then reported as a separate evidence family.

## 5. Dated source and publication provenance — 2026-12-16

The source snapshot assessed for these requirements remains the **local application commit** `8a593f21aecc1c0c19af92b4580688d7a09f467e`; the historical audit/review date remains 2026-12-11 UTC. This file's content-refresh timestamp is the sandbox-clock reading `2026-12-16T12:16:29Z` UTC / `2026-12-16T17:46:29+05:30` IST. No proposed case was executed at this refresh.

The previous documentation publication was commit `eb73076347d5ba9bd29638d0a7f723fd6db054a5`, parent `0f489850fcd08890244435736912903f4df4f500`. It did **not** include audited application commit `8a593f21aecc1c0c19af92b4580688d7a09f467e`. At the pre-correction remote check, target branch `arena/fc407af1-govclaim-studio` was at `401f89eff524c930aefbf1904836997f6398fa14` (parent `eb73076347d5ba9bd29638d0a7f723fd6db054a5`); the audited application commit is not an ancestor of that remote HEAD. Source synchronization, release parity and current remote application verification are not established.

This acceptance specification is a proposed test design only. The five-document correction and publication do not change application code or executable tests. Historical counts remain historical; browser E2E, exact-audited-HEAD Windows packaging, private-PDF regression, official-form parity and submission readiness remain unverified/not established as described in the dossier.
