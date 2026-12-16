# GovClaim Studio — Audit Completion Dossier

**Review-reference date:** 2026-12-11 (UTC; preserved historical date)  
**Latest recorded refresh metadata:** `2026-12-11 (UTC; exact refresh time not recorded)`  
**Repository:** `v8byvishal/GovClaim-Studio`  
**Active branch:** `arena/fc407af1-govclaim-studio`  
**Reviewed application source:** `HEAD` `8a593f21aecc1c0c19af92b4580688d7a09f467e`  
**Dossier status:** audit documentation package refreshed with the A–I source-only assessment, owner-approved policy decisions, and a 21-case acceptance design; product-verification gate **NOT CLEARED**.

## 1. Decision

Two gates are kept distinct:

1. **Audit artifact gate — COMPLETE.** The 11-item audit deliverable set is present: seven existing audit artifacts plus the four missing items now produced (`AUDIT_TEST_RESULTS.md`, both catalogs, and `AUDIT_MANIFEST.json`). This dossier is the additional handoff summary. Artifact sizes and SHA-256 digests are in the manifest; its own digest is externalized in `AUDIT_MANIFEST.sha256` to avoid recursive self-hashing.
2. **Product verification gate — NOT CLEARED.** The current A–M result remains **21 passed, 1 failed (Group H)**. Group H is **MISSING / UNVERIFIED**, not a confirmed runtime defect. Browser runtime behavior is **NOT VERIFIED**. The private-source regression and a Windows executable built from this exact `HEAD` were not run. The software is not certified error-free, official-form compliant, or submission-ready.

This update changes documentation, status metadata, and test design only. No application code or executable test was changed; the existing A–M probe is untouched. The new 21 owner-policy cases are proposed and unexecuted. Audit documents and acceptance artifacts are working-tree deliverables, not part of the reviewed `HEAD` commit.

## 2. Scope and evidence boundary

The audit covers the current GovClaim source at the exact `HEAD` above: the single-page UI, Python HTTP routes and application/domain modules, existing test suite, the synthetic A–M suite, and available source/build metadata. The supplied HFOS HTML was not used as evidence of current GovClaim functions or controls. The audit is source/API evidence, not a security certification, a manual browser walkthrough, private-input regression, official-form review, or current-HEAD package test.

Privacy boundary: no claim payloads were opened or copied into the dossier. Public synthetic tests use isolated temporary stores. The private bill PDFs were absent and were not exercised. No patient identifiers, private screenshots, or PDF text were added to the catalog or report.

## 3. Verification results

| Evidence family | Result | Decision / limit |
|---|---|---|
| Existing project suite, acceptance directory excluded | **361 passed, 49 skipped, 0 failed** in 43.09 seconds on an isolated `git archive HEAD` source snapshot | Mixed test suite, not a unit-only count. Exact command and skip accounting are in `AUDIT_TEST_RESULTS.md`. |
| Synthetic adversarial A–M suite | **21 passed, 1 failed, 22 total** in 12.24 seconds | Group H static selection/bulk probe is the only failure. Do not hide, weaken, or reclassify it without scope/runtime evidence. |
| Private-source selection | **1 passed, 49 skipped** in 1.34 seconds | Required private sources/workspace-only audit input were unavailable. No private-PDF regression result. |
| Focused J/K subset | **2 passed, 20 deselected** | A subset of A–M; not additional independent coverage. |
| Inline-script syntax | 7 of 7 current inline scripts parsed with Acorn 8.19.2 / Node v22.22.3 | Syntax only; scripts were not executed. |
| Browser E2E / rendered DOM | **NOT RUN / NOT VERIFIED** | No browser runtime or automation package was available. |
| Exact-`HEAD` Windows portable EXE | **NOT RUN** | Historical Windows CI evidence is for a different source commit. |

These counts remain separate; skipped/private/browser/Windows evidence is not inferred from the 361 passing tests. The documentation refresh date does not mean tests were rerun and does not alter the 2026-12-11 review-reference date.

## 4. Source inventories completed

- **Function catalog:** `HFOS_FUNCTION_CATALOG.csv` contains **871 source spans**: 452 Python function/method AST definitions across 33 `app/**/*.py` files and 419 JavaScript function declaration/expression/arrow AST nodes across seven inline script blocks. It records source path, symbol/context, kind, line/column span, script block, literal route evidence where present, and source SHA-256. Each extracted function node is represented once; anonymous callbacks are included.
- **UI/interaction catalog:** `HFOS_UI_AND_INTERACTION_CATALOG.csv` contains **296 unique HTML IDs**, no duplicate IDs, with page, element/role, accessible or visible label where available, markup line, static JS reference/event-registration sites, and selective route annotations. Static listeners are recorded for 75 ID rows at 87 source sites; route/data-path notes appear on 149 rows (including save-payload fields). It is static source inventory, not a behavioral trace result.
- **Markup summary:** 108 buttons, 94 inputs (84 default/text-type, 6 password, 4 file), 8 selects and 2 textareas; no checkbox inputs in current markup. The page has dynamic row actions, including per-row sheet deletion; these are not evidence of general selection or bulk actions.
- **Route/operation trace:** `FRONTEND_BACKEND_FUNCTIONAL_AUDIT.md` now maps primary controls and flows to frontend functions, request paths, server dispatch/handlers, domain modules, persistence/output and evidence limits. It lists 16 GET and 36 POST API path patterns observed in `Handler.do_GET`/`do_POST`.

The filename prefix `HFOS_` is retained for the requested artifact names; both CSVs explicitly scope their contents to the current GovClaim application and exclude the supplied HFOS reference source.

## 5. Material findings and unresolved questions

### Verification blockers

- **Group H:** no checkbox control plus explicit selection/bulk marker was found in the static markup. This means MISSING / UNVERIFIED, not proof that runtime code cannot create controls. Browser verification is required before a product verdict.
- **Private source inputs:** required historical PDFs and the private workspace input audit were absent; private-input regression remains unverified.
- **External contracts:** no authorized live CGHS portal sample or confirmed production base-rate/currency source is available. These pricing-source gaps are separate from the owner-approved duplicate/consolidation policies recorded below. Railway base-rate structure and official output form remain unconfirmed; the product must not invent these inputs.
- **Browser and Windows package:** neither browser E2E nor a Windows build from this exact source commit is evidenced.
- **Official status:** PDFs remain internal/draft artifacts; official-form parity and submission readiness are not established.

### Source-level lifecycle / UI policy findings

- The visible Save draft action is manual; no autosave or unsaved-change guard was found in the inspected UI.
- `ClaimStore.delete()` exists, but no claim-delete route or visible saved-claim delete action was found in the GET/POST handler and current markup.
- Per-claim duplicate review exists; no save-time cross-bill duplicate comparison was found.
- **Patient-field correction path distinction:** the visible form-save flow sends changed values through generic `POST /api/claims`; it does not call the dedicated `/corrections/patient` or `/corrections/undo` routes and does not show the dedicated reason prompt. Acceptance F tests the dedicated API only. This mismatch in mechanisms requires owner policy review and browser verification; it is not mislabeled as a confirmed bug or as a reason-gated UI pass.
- No Railway correction-undo route was established. Railway corrections and voids retain source evidence; the current UI requires a reason, holds returned records in Railway state, and persists them on the next explicit Save draft.

These are evidence-backed source observations and product-policy questions. They are not all failed acceptance assertions.

## 6. Repository and synchronization state

The active branch is `arena/fc407af1-govclaim-studio`, with local `HEAD` `8a593f21aecc1c0c19af92b4580688d7a09f467e`. The recorded remote ref `origin/arena/fc407af1-govclaim-studio` is `0f489850fcd08890244435736912903f4df4f500`; the refs remain **one commit ahead and one behind** each other, with no upstream tracking marker. No merge, reset, push or synchronization action was taken. Audit and acceptance deliverables are untracked; application source remains the reviewed `HEAD` snapshot.

## 7. Required next steps, in order

1. **Resolve Group H scope** with the owner; if selection/bulk behavior is required, implement and exercise the visible UI in a browser-capable environment without weakening the existing adversarial probe.
2. **Review patient edit/correction policy:** decide whether ordinary visible edits require the dedicated reason/evidence/undo path; align the UI and tests before claiming an audited correction workflow.
3. **Run browser E2E** on CGHS extraction, optional portal, bill calculation, save/reopen, duplicate/rate review, PDFs, Railway import/correction/void/finalization, and Settings. Keep the browser result distinct from API/static evidence.
4. **Obtain authorized source inputs** for CGHS portal/rate decisions, Railway catalogue/base-rate semantics and official templates. Keep private patient sources in the approved private environment; do not add them to public fixtures or Git.
5. **Run private-source regression** in the controlled private workspace and report only non-sensitive results.
6. **Build and exercise the Windows portable application** from the exact reviewed source commit, recording build provenance and SHA-256.

## 8. Deliverable index

| Artifact | Purpose |
|---|---|
| `CURRENT_DEVELOPMENT_INTERROGATION.md` | Repository/source/history and evidence snapshot. |
| `ADVANCED_ACCEPTANCE_TEST_REPORT.md` | A–M group results and evidence boundaries. |
| `FRONTEND_BACKEND_FUNCTIONAL_AUDIT.md` | Expanded UI-to-route-to-handler trace and candidate gaps. |
| `GOVCLAIM_FINAL_PRODUCT_BLUEPRINT.md` | Current behavior, target boundaries and release gates. |
| `CONFIRMED_BUG_FIX_REGISTER.md` | Historically confirmed fix and non-bug evidence gaps. |
| `HFOS_GOVCLAIM_PARITY_MATRIX.csv` | 30 feature-level parity rows. |
| `MICRO_FEATURE_STATUS.csv` | 48 micro-feature status rows, including owner/startup and merge-policy gaps. |
| `AUDIT_TEST_RESULTS.md` | Exact test commands/results, skips and verification limits. |
| `HFOS_FUNCTION_CATALOG.csv` | Complete current-app Python/inline-JavaScript function-node inventory. |
| `HFOS_UI_AND_INTERACTION_CATALOG.csv` | Current static HTML ID/interaction catalog. |
| `AUDIT_MANIFEST.json` | SHA-256/size inventory for source inputs, audit outputs and test assets. |
| `AUDIT_MANIFEST.sha256` | Non-recursive SHA-256 sidecar for the manifest. |
| `tests/acceptance/OWNER_POLICY_ACCEPTANCE_SPEC.md` | Owner-approved policy and exact proposed acceptance cases (not executable/not run). |
| `AUDIT_COMPLETION_DOSSIER.md` | This audit-gate conclusion and handoff. |

**Final statement:** the audit documentation gate is complete, but the application verification gate remains open. No claim of perfect, error-free or officially submission-ready software is warranted.

## J. Owner-approved policy update and source-only requirement assessment (A–I)

**Assessment reference date:** 2026-12-11 (UTC; historical review date retained)  
**Reviewed application source:** `HEAD` `8a593f21aecc1c0c19af92b4580688d7a09f467e`.  
**Decision status:** The owner has resolved the conflicting-rate and Railway auto-consolidation policies. The requirements below are approved future behavior; they are **not implemented**.  
**Change boundary:** this update edits audit documentation, the micro-feature CSV, acceptance README and a Markdown test-design specification only. No application code or executable test changed; `tests/acceptance/test_adversarial_a_m.py` is unchanged. The 21 proposed policy cases were not run. Historical counts are unchanged.

“Partial” describes existing source support, not acceptance. Every target requirement remains subject to implementation, then the appropriate separate API/browser/private-source verification. The Group H marker in A–M is unrelated to owner requirement H (progress reporting).

### J.1 A–I status at the reviewed source baseline

| Req. | Status | Existing source evidence | Approved target and remaining gap |
|---|---|---|---|
| **A — Vishal Chauhan / OWNER · ADMIN identity** | **MISSING** | The shell shows GovClaim Studio/GC, not the named owner. No release-owned owner identity field was found in claim, patient, hospital or settings models. The existing owner-created PIN protects selected admin actions; it is not an owner identity. No ordinary owner-write route or backup/restore route was found. | Render the exact owner identity as application/release metadata, separate from patient/hospital/claim values. Ordinary UI, API, import, backup/restore, claim-edit, Settings and Admin operations must not alter it. Only an authorized application update may change it. Preserve owner-created PIN setup; never introduce a hardcoded/default PIN. Identity display is not authentication. |
| **B — Short startup transition** | **MISSING** (general reduced-motion CSS exists) | CGHS is active at initial load; there is no dedicated splash or direct one-time startup transition. Existing page-entry motion and `prefers-reduced-motion` CSS do not establish this behavior. | Add a short, subtle, local/offline animated transition directly into billing; do not wait for APIs/data, respect reduced motion, avoid unnecessary delay, and never replay on in-app navigation. |
| **C — Main Government Bill workspace** | **PARTIAL** | CGHS portal paste/parse/`Load Into Bill` and a bill sheet exist; the sheet lacks Unit, and hospital-PDF/patient/portal panels precede the lower sheet. Unknown code/rate values remain pending/candidate-only. | Keep CGHS main bill rows sourced from portal paste and `Load Into Bill`; do not invent rows, descriptions, rates or amounts. Make the main table/provenance and required fields usable in the primary workspace. The hospital PDF is for pharmacy/consumables extraction and reconciliation, not a source for fabricated main rows. |
| **D — Hospital-PDF pharmacy/consumables review** | **PARTIAL** | Extraction preserves descriptions, references, quantity/unit, raw/parsed rate/amount, source text/page and QC fields. The rendered review does not establish complete source detail or an integrated visible Needs Review queue for every uncertain/unclassified row. | Preserve every uncertain source row for visible review, including strength/form evidence when present. Keep missing values blank/pending; verify complete extraction and rendered review separately, including in authorized private-source testing when inputs are available. |
| **E — Manual differing-rate consolidation and duplicate safety** | **PARTIAL** | `app/duplicates.py` provides explicit manual decisions, source rows/rates/amounts, summed quantities/actual amounts, history and undo. Different-rate rows can be manually approved through a generic `user` decision; that is not Owner · Admin authorization. The current Railway label is `Multiple source rates — see item details`, not the required exact label. No automatic merge path was found. | **Different rates are not a universal no-merge rule.** Never auto-consolidate conflicting-rate rows. Manual consolidation is allowed only after billing identity is confirmed and Owner · Admin explicitly approves. Preserve each source row/rate/amount/quantity and child breakdown; sum quantities and actual source amounts only; never average or imply one rate × combined quantity. Show exactly `Multiple Source Rates — See Details`; retain undo/revision history. Block merges across distinct strength, formulation, pack, unit, department or payer group. |
| **F — CGHS two-part workflow** | **PARTIAL** | `bill_rows` (portal) and extracted department `line_items` (hospital PDF) remain separate. HFOS bill logic does not add supporting annexures twice and reconciles only explicit supported summary mappings. | Preserve the portal → `Load Into Bill` main-row source and the hospital-PDF pharmacy/consumables extraction/reconciliation source. Keep unknown/unmapped evidence visible, count supporting amounts once, and validate the complete path in a browser when available. |
| **G — Railway PDF workflow and safe auto-consolidation** | **PARTIAL** | Railway is PDF-driven and scheme-isolated; current `consolidate()` applies approved decisions and finalization blocks unresolved groups. Source review found no deterministic auto-consolidation path. The reviewed item schema does not expose a distinct row-currency field. | Railway main bill rows come from hospital-PDF extraction; use Railway-only approved codes/mappings, never CGHS. Automatic consolidation is allowed only inside the same active bill and only for same approved Railway code, compatible deterministically normalized description, department, payer group, unit, applicable strength/formulation/pack, source rate and verified currency. Sum source quantities and actual source amounts; retain the common source rate, every original row/reference, audit and undo. Any conflict or missing evidence stays separate for manual review. Differing rates remain eligible only for the manual Owner · Admin path in E. |
| **H — Compact progress reporting** | **PARTIAL** | Both schemes show eight informational progress areas based on data presence/mapping/saved ID. Existing static checks do not prove workflow completion or attention states. | Add explicit progress/review states for procedures, investigations, ward charges, pharmacy/consumable subtypes, duplicate review, reconciliation and final-PDF attention. Do not present “saved” as “preview reviewed” or as final approval. This requirement H is not the A–M Group H selection/bulk probe. |
| **I — Full acceptance evidence** | **PARTIAL — NOT ESTABLISHED** | Existing project and synthetic A–M results cover selected API/static paths only. No named identity, startup behavior, browser-complete two-part flow, exact differing-rate owner approval, safe Railway auto-consolidation or complete progress attention requirement has been accepted. | Add and run the cases specified in `tests/acceptance/OWNER_POLICY_ACCEPTANCE_SPEC.md` only after explicit implementation approval. Keep API, browser, private-source and package evidence separate. The specification's 21 cases are proposed test design, not executed results. |

### J.2 Owner-approved policy details (future behavior, not current capability)

**Differing source rates:** Conflicting-rate rows are never auto-merged. The reviewer may request a manual consolidation only if item identity is confirmed. An authenticated Owner · Admin must approve it. Distinct billing identities (strength, formulation, pack, unit, department or payer group) are hard blocks. Store every child row and source reference with its own quantity, rate and amount; sum quantity and actual source amounts (integer paise/Decimal). Do not calculate a representative/average rate or multiply one displayed rate by the combined quantity. Display exactly **`Multiple Source Rates — See Details`**. Undo must restore the original effective rows without deleting the merge/undo events; saved revisions retain both source evidence and decisions.

**Railway automatic quantity consolidation:** It may run only within the same active Railway bill, after deterministic matching establishes all of: the same approved Railway code; compatible normalized description; same department and payer group; same unit; same applicable strength/formulation/pack; same source rate; and same verified currency. Sum source quantities and source amounts; retain the common rate, child rows/references, audit trail and undo. Any mismatch, conflict, or unverified field leaves rows separate for manual review. Conflicting rates never enter the automatic path. Railway must never consume CGHS codes/mappings. The current reviewed records do not expose explicit row-currency evidence; future logic must fail closed unless source/bill currency is verified or an explicitly approved and tested INR source contract establishes it.

**Owner identity and shell:** Show `Vishal Chauhan` and `OWNER · ADMIN` as immutable application/release identity. Ordinary UI/API, imports, backups/restores, claim edits and settings cannot change it; only an authorized application update can. Do not introduce a hardcoded default PIN. The startup is a short, animated, offline/reliable direct transition into billing, respects reduced motion and does not replay on navigation.

**Two-part workflows and output:** CGHS main bill rows come from portal paste and `Load Into Bill`; the hospital PDF supplies pharmacy/consumables extraction and reconciliation. Railway main bill rows come from its hospital PDF with automatic extraction, Railway-only code matching and the safe consolidation gate above. Preserve uncertain items for review and do not invent source values. Both outputs should follow the familiar **HFOS Final - Bill** presentation without claiming official submission compliance.

### J.3 Existing evidence and limitations

Recorded results from the earlier audit (not rerun for this documentation update):

- Existing mixed project suite, excluding `tests/acceptance/`: **361 passed, 49 skipped, 0 failed** in **43.09 seconds**.
- Synthetic A–M: **21 passed, 1 failed, 22 total** in **12.24 seconds**. The sole failure is `tests/acceptance/test_adversarial_a_m.py::test_h_bill_workspace_exposes_real_row_selection_and_bulk_action`, a static **MISSING / UNVERIFIED** checkbox/selection-scoped bulk probe. Dynamically built runtime controls are not ruled out; this is not a confirmed runtime defect and is not owner requirement H (progress). The probe was not changed or weakened.
- Private selection: **1 passed, 49 skipped** in **1.34 seconds**; five required private PDFs and `PROJECT_INPUT_AUDIT.md` were absent, so no private-PDF regression was exercised.
- Focused J/K subset: **2 passed, 20 deselected** in **1.79 seconds**; it is not additive to A–M.
- Browser E2E and exact-HEAD Windows packaging: **NOT RUN**. Official-form parity/submission readiness: **NOT ESTABLISHED**. Live CGHS portal mapping and Railway production rate/currency contract remain unverified.
- Existing `tests/test_duplicates.py::test_different_rates_preserved_and_flagged` is evidence for manual differing-rate consolidation and per-row preservation, not automatic merge behavior or owner-only authorization. `tests/test_railway_corrections.py::test_railway_duplicates_merge_only_when_approved` is approval-based, not automatic. Neither proves the exact requested display label or the new revision/identity gates.
- The 21 proposed owner-policy cases were **not executed**. No test result is claimed for this update.

### J.4 Acceptance specification and implementation hold

`tests/acceptance/OWNER_POLICY_ACCEPTANCE_SPEC.md` contains 21 proposed exact cases covering owner identity and PIN setup, startup, CGHS source boundaries, review retention, manual differing-rate merge math/label/undo/identity blocks, Railway safe-match positives and mismatch/rate/currency/scope negatives, Railway/CGHS isolation, revisions, and progress. `tests/acceptance/README.md` links the design. Neither file adds executable assertions; the existing A–M file remains unchanged.

The policy decisions are resolved, but **implementation approval is still required**. Keep the application-code gate closed until the owner explicitly authorizes implementation. After authorization, implement the approved policy and run the new cases as a distinct evidence family; then run browser/private/package checks in their own environments. No current test count or report should imply those future cases passed.
