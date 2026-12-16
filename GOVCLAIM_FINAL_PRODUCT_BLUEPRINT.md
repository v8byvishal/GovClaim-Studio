# GovClaim Studio — Final Product Blueprint

**Blueprint date:** 2026-12-11 (UTC)  
**Prior refresh metadata (historical, before this correction):** `2026-12-11 (UTC; exact refresh time not recorded)`  
**Documentation correction content refresh (sandbox clock):** `2026-12-16T12:16:29Z` UTC / `2026-12-16T17:46:29+05:30` IST  
**Application source audit baseline:** local application snapshot `8a593f21aecc1c0c19af92b4580688d7a09f467e`, inspected on `arena/fc407af1-govclaim-studio`  
**Status:** evidence-based product blueprint with an A–I source-only assessment and owner-approved policy addendum. It distinguishes existing behavior from future requirements; policies are recorded, but application implementation is not authorized by this document.

## 1. Product purpose and promise

GovClaim Studio is a local bill-preparation workspace for hospital claim documents. It ingests source hospital PDFs, preserves extraction evidence, supports scheme-specific review, calculates only from approved/explicit sources, records corrections and approvals, and produces internal review PDFs.

The product **does not** claim to submit a claim to a government portal, certify an official form, choose an unconfirmed production rate column, or replace source evidence with guessed values. Its outputs are internal preparation artifacts unless an authorized owner later supplies and approves a verified official format.

## 2. Non-negotiable product principles

1. **Source-backed, non-fabricating data.** Unknown patient, hospital, rate, date, code or finance values remain blank/pending; candidates are not silently applied.
2. **Evidence preservation.** Retain raw portal paste, source-page references, extracted originals and correction history. Corrections change the effective value without overwriting the extraction snapshot.
3. **Scheme isolation.** CGHS and Railway have separate catalogues, rate mappings, source rules and review states. Railway does not consume CGHS portal paste or CGHS rate codes.
4. **Human review for risky transformations.** Mappings, custom codes and manual items require explicit decisions. Differing-rate records never merge automatically; manual consolidation of a differing-rate group is Owner · Admin-approved only after identity is confirmed. The only automatic consolidation path approved here is the narrowly gated Railway exact-match path; preserve source rows and reversible history.
5. **Financial integrity.** Use Decimal/integer-paise logic, keep printed and calculated totals distinct, report mismatches, and never double-count supporting annexures.
6. **Honest document status.** Standard and HFOS-style outputs are internal and non-official. Railway finalization is an internal consolidation, not an official Railway submission format.
7. **Local privacy boundary.** Keep claim data local and encrypted; keep private source PDFs out of public fixtures and Git. Use synthetic acceptance data and isolated temporary stores.

## 3. Product users and responsibilities

The workflow assumes a local operator who prepares and reviews a bill, plus an administrator for protected rate-override actions. These are workflow concepts, not evidence of a full multi-user authorization or audit service. The permanent shell identity is `Vishal Chauhan` / `OWNER · ADMIN`, application/release metadata rather than patient, hospital or claim data; ordinary UI/API/import/backup/restore/claim/settings operations cannot change it, and only an authorized application update may do so. The existing admin PIN is owner-created; do not add a hardcoded default. Identity display is not authentication, and this audit does not certify the security model.

- **Operator:** imports a hospital PDF, reviews extraction and source evidence, enters/loads bill rows, resolves candidates, corrects patient values with a reason, saves and previews internal output.
- **Reviewer:** reviews duplicates, catalogue matches, corrections, warnings and source-vs-computed reconciliation; approves/rejects only with explicit evidence.
- **Administrator:** manages protected overrides/settings where enabled; does not make the app's unconfirmed base-rate column authoritative.

## 4. Current product architecture (source-observed)

| Layer | Current implementation | Main evidence |
|---|---|---|
| Frontend | Static single-page HTML with inline JavaScript and four top-level pages: CGHS Billing, Railway Billing, Saved Bills, Settings | `app/static/index.html` |
| HTTP backend | Python standard-library `http.server`, GET/POST API routes; default local bind recorded as `127.0.0.1:8765` | `app/server.py` |
| Extraction | PDF text/layout extraction, optional local OCR fallback, profile support, patient/finance/department schemas | `app/extraction/`, `/api/extract` |
| CGHS portal/bill calculation | Portal parser, evidence retention, Decimal bill-sheet computation and approved-source lookup | `app/portal.py`, `app/billsheet.py`, `app/money.py` |
| Duplicate and Railway workflows | Candidate analysis, approval/undo records, Railway corrections/voids/manual items and consolidation gate | `app/duplicates.py`, `app/railway_workflow.py`, `app/railway_rates.py` |
| Claim persistence | Scheme-scoped JSON claim records, revisions/history; encryption envelope uses AES-256-GCM and a Windows DPAPI CurrentUser-wrapped key for packaged Windows data | `app/storage.py`, `app/crypto.py`, `app/paths.py` |
| Internal documents | Standard Bill Sections A–E, legacy DRAFT PDF, HFOS-style Final Bill preview and Railway-gated internal final presentation | `app/standard_bill.py`, `app/pdfgen.py`, `app/hfos_bill.py`, `app/server.py` |

The architecture is local-first; this is not evidence of a cloud service, a user-to-user workflow, or browser-based remote access. Source review and local API tests do not establish deployment security or Windows package behavior for the current commit.

## 5. Target workflows and explicit boundaries

### 5.1 CGHS claim preparation

1. Create a new draft and attach the complete hospital source PDF.
2. Extract patient/bill fields, department rows and printed financial values; expose evidence/warnings and leave unknown fields blank.
3. Paste CGHS portal content into the dedicated source panel for the main bill. Preserve raw text and unrecognized lines; keep parsed rows low-confidence/pending until a real authorized sample confirms the portal mapping.
4. Use **Load Into Bill** to copy only source-backed portal rows into the CGHS main bill sheet. Resolve codes/rates only from allowed sources; compute quantities, adjustment factors and amounts using Decimal/paisa rules; flag mismatches and repeated rows without automatic consolidation or invented values. The hospital PDF supplies pharmacy/consumables extraction and reconciliation, not fabricated CGHS main rows.
5. Review duplicate groups, mappings, patient corrections and finance discrepancies. Require reasons/approval where the relevant workflow specifies them; keep reversible history.
6. Save/reopen the draft, review the Standard Bill or HFOS-style preview, and print/export only with its internal/non-official status visible.

**Current state:** API-level support for the tested portal/compute/save/reopen/preview paths is present. No real CGHS portal sample or confirmed production base-rate column is available. Autosave, delete and cross-bill duplicate review are not evidenced by the current source audit.

### 5.2 Railway claim preparation

1. Create a Railway draft and attach the hospital bill PDF; do not show or consume a CGHS portal-paste source.
2. Extract and review patient, finance, department, pharmacy and consumable rows with source evidence.
3. Preview and validate a user-supplied Railway CSV; commit only clean rows after preview. Preserve original rate columns. Do not infer which column is the production base rate or enable production pricing until an authorized owner confirms the schema.
4. Add a manual Railway item only with explicit description, quantity, unit, rate and reason; retain pending/approved state. Corrections and voids preserve original evidence.
5. Automatically consolidate Railway rows only when every deterministic exact-match condition passes within the same active bill: approved Railway code, compatible normalized description, same department/payer group/unit/applicable strength-formulation-pack, source rate and verified currency. Sum source quantities and actual amounts; retain the common source rate, every original row/reference, audit record and undo. Conflicts or missing evidence remain separate for manual review; differing rates never enter the automatic path. Any manual differing-rate consolidation requires confirmed identity and explicit Owner · Admin approval.
6. Generate the internal Railway final bill only after its blocking validation passes. Keep its non-official/not-submission-ready notice visible.

**Current state:** Railway import preview/commit, rate-pending behavior and gated internal final route pass synthetic API checks. Existing consolidation is approval-based; no automatic quantity-consolidation path or owner-only merge authorization was found. No real Railway catalogue/base-rate/currency contract was provided. The future approved exact-match policy is not implemented.

### 5.3 Saved claim and review lifecycle

- Save, list, reopen and revise within one scheme; preserve the claim ID and prior revision snapshots.
- Record patient corrections with reason, source evidence and undo history; keep extraction immutable.
- Offer explicit Standard Bill, draft PDF and HFOS preview routes with status labels.

**Current state:** synthetic API tests cover save/reopen/revision, scheme isolation, the dedicated reason-gated correction/undo API, and PDF artifacts. The visible form-edit path is separate: the UI collects edits into the generic manual `POST /api/claims` payload and does not call `/corrections/patient` or `/corrections/undo`; source review did not find a per-field reason prompt on that path. This UX/policy distinction needs owner review and browser verification; the API test must not be presented as proof of a reason-gated UI workflow. Saved-claim deletion and autosave are not exposed by the inspected UI/server routes.

## 6. Product UI blueprint

### Existing interface

The four-page interface keeps CGHS and Railway workflows separate. CGHS has portal paste and a bill-entry sheet. Railway has a hospital-PDF-only workflow, catalogue import, manual code/item controls, correction/void and duplicate review. A–E quick links and an informational F progress panel appear in the current screens; the progress panel is not a final-validation score. Saved Bills and Settings are separate pages.

### Proposed completion experience (not implemented by this document)

- Preserve the clear scheme boundary while making a user's active bill the center of the workflow.
- Show the immutable `Vishal Chauhan` / `OWNER · ADMIN` shell identity separately from claim data; ordinary screens and APIs cannot edit it.
- Add a short, subtle, local animated startup transition directly to billing. Do not wait on network/API readiness; respect reduced motion and do not replay on navigation.
- Keep patient/bill identity, hospital-PDF source, optional CGHS portal source, row sheet, duplicate/rate review, finance reconciliation and PDF preview discoverable without hiding source provenance.
- Add a deliberate saved-claim lifecycle with confirmation and audit behavior before exposing deletion, autosave, or bulk operations.
- If selection/bulk actions are in scope, show selection scope, selected-count, reversible/irreversible consequences and an explicit confirmation before applying changes. Verify behavior in a browser, not by static token checks.
- Keep settings/admin controls secondary to claim preparation. Do not reintroduce unrequested dashboard/settlement/analytics modules from the HFOS reference.

This is a direction, not an approved redesign specification. Existing pages should not be collapsed or replaced without owner review.

## 7. Data, pricing and document contracts

### Pricing and lookup

- CGHS catalogue reference columns are `rate_non_nabh`, `rate_nabh`, and `rate_super_speciality`; the catalogue metadata leaves `base_rate_column` unset and `ward_multiplier_applied` false. No production base rate can be inferred from the available metadata.
- Railway CSV import preserves supplied headers/columns. `base_rate_column` remains unset, so a production rate is not selected automatically.
- Keep candidate matches separate from approved mappings. OCR-like code variants must never silently replace typed/source codes.
- Every computed amount must retain a visible source/precedence marker and the input/output values required for review.

### Duplicate, rate and identity contract (approved target; not implemented)

- **Differing rates:** never auto-consolidate. Manual consolidation is permitted only after the billing identity is confirmed and an authenticated Owner · Admin explicitly approves it. Distinct strength, formulation, pack, unit, department or payer group is a hard block.
- Preserve every child source row/reference, quantity, source rate and actual source amount. Sum quantities and actual amounts; never average rates or imply one rate multiplied by combined quantity. The exact multi-rate display is `Multiple Source Rates — See Details`. Preserve undo and revision history.
- **Railway auto-consolidation:** the only automatic path approved here is within the same active Railway bill and requires the same approved Railway code, compatible normalized description, department, payer group, unit, applicable strength/formulation/pack, source rate and verified currency. Sum source quantities/amounts and retain common rate, original evidence, audit and undo. Any mismatch or missing evidence stays separate for manual review. Never use CGHS codes or mappings.
- No distinct per-row currency field was found in the reviewed extraction/consolidation schema. Fail closed unless source/bill currency is verified or a separately approved, tested INR source contract establishes it.

### Data persistence and privacy

- Development claims live under repository `data/claims/`; `data/claims/.gitkeep` is the only tracked path and runtime paths under `data/claims/*` are ignored. No claim payload was opened for this blueprint.
- Packaged Windows user data is stored under the per-user local application-data location and protected by an AES-GCM data key wrapped with Windows DPAPI CurrentUser, according to source inspection.
- Public tests use synthetic names/codes and `tmp_path` storage. Private PDFs, screenshots and patient data are not permitted in public fixtures or reports.

### Output contract

- Standard Bill: structured Sections A–E from source/effective corrected values; missing fields remain blank; internal standardized output, not an official submission template.
- HFOS Final - Bill preview: familiar CGHS/Railway presentation goal with source-backed values and visible pending/unpriced states; `submission_ready: false`. This does not claim official-form parity or submission compliance.
- Legacy draft PDF: separate DRAFT-marked path.
- Railway final: validation-gated internal consolidation; never call it an official Railway form.

## 8. Release acceptance gates

A production-ready sign-off requires all of the following, each with its own evidence record. The 21 owner-policy acceptance cases are design-only and have not been added or run; application implementation remains gated on explicit owner authorization.

| Gate | Current evidence | Required before claim |
|---|---|---|
| Existing Python tests | 361 passed, 49 skipped, 0 failed in the separate repository test run | Review skip reasons; preserve result and exact commit. |
| A–M synthetic acceptance | 21 passed, Group H static probe fails as MISSING / UNVERIFIED | Resolve H scope and obtain runtime/browser evidence; do not hide the red result. |
| Browser E2E | Not run; browser tools unavailable | Run main CGHS/Railway/save/reopen/preview workflows in a browser-capable environment. |
| Private-source regression | Required PDFs absent; private tests skipped | Use approved private-source channel in controlled environment; never publish inputs. |
| Portal/rate source confirmation | Real CGHS portal sample and authoritative base-rate decisions absent; Railway base-rate contract unconfirmed | Owner-authorized samples and explicit rate-source decisions. |
| Visual parity | Synthetic PDF extraction/raster review recorded; actual two private BPLIP reference PDFs unavailable | Compare authorized reference documents in private workflow and record non-sensitive findings. |
| Windows EXE | Historical Windows run targets a different source commit than the local HEAD | Build and test from the exact reviewed commit; record artifact hash and packaged E2E results. |

## 9. Prioritized open work (no dates or estimates)

1. **P0 — resolve evidence gaps:** confirm Group H scope and implement/test if required without weakening its existing probe; run browser E2E; obtain authorized source samples; confirm production-rate/currency contracts; implement the already approved owner policies only after explicit authorization; build/test exact-HEAD Windows artifact.
2. **P1 — settle lifecycle policy:** decide autosave, unsaved-change warning, saved-claim deletion and cross-bill duplicate detection. Design data retention and review evidence before UI implementation.
3. **P2 — refine the workflow UX:** owner-review any navigation/workspace consolidation; keep CGHS/Railway isolation, sources and blocking-vs-notice status visually explicit.
4. **Continuous — preserve test boundaries:** keep unit, API, static UI, synthetic workflows, browser E2E, private-source regression and Windows EXE evidence in separate sections and never infer one from another.

## 10. Related evidence

The following paths are historical evidence cross-references, not a GitHub publication manifest. The four supporting artifacts and the source catalogs are workspace-only and absent from the fetched remote; they are not included in this five-document correction. See `AUDIT_COMPLETION_DOSSIER.md` §K for the inspected support-artifact status.

- `AUDIT_COMPLETION_DOSSIER.md` — completion-gate decision and handoff.
- `AUDIT_TEST_RESULTS.md` — exact historical run ledger and evidence-family accounting.
- `tests/acceptance/OWNER_POLICY_ACCEPTANCE_SPEC.md` — owner-approved policy and 21-case test design; not executable or run.
- `AUDIT_MANIFEST.json` / `AUDIT_MANIFEST.sha256` — artifact/source hashes and non-recursive manifest checksum.
- `HFOS_FUNCTION_CATALOG.csv` — current GovClaim Python and inline-JavaScript AST inventory (the HFOS reference is excluded).
- `HFOS_UI_AND_INTERACTION_CATALOG.csv` — 296 current HTML IDs, static references/listeners and selected route annotations.
- `ADVANCED_ACCEPTANCE_TEST_REPORT.md` — A–M outcomes and evidence categories.
- `FRONTEND_BACKEND_FUNCTIONAL_AUDIT.md` — detailed route/control trace and candidate gaps.
- `CURRENT_DEVELOPMENT_INTERROGATION.md` — repository state and historical build/source facts.
- `HFOS_FINAL_BILL_PARITY.md` — renderer decisions and known visual/source-reference limitations.
- `PRODUCT_ALIGNMENT_REPORT.md` — historical alignment record; several early sections predate the current bill sheet and HFOS preview and should not be read as current implementation status without its later sections.

## J. Owner-approved policy update — A–I source-only status and implementation gate

**Source baseline:** local `HEAD` `8a593f21aecc1c0c19af92b4580688d7a09f467e`, branch `arena/fc407af1-govclaim-studio`. This update is documentation/test design only: no application code or executable test changed, and no browser walkthrough was performed. Historical counts were not rerun. The owner has resolved the policies below; implementation remains unauthorized pending explicit approval.

### J.1 A–I status at the source baseline

| Req. | Status | Current behavior | Approved target / evidence gap |
|---|---|---|---|
| **A. Owner identity** | **MISSING** | Shell branding is GovClaim Studio/GC; no named owner identity record exists. Owner-created Admin PIN is not identity. | Permanently show `Vishal Chauhan` / `OWNER · ADMIN` as application/release metadata. Immutable through ordinary UI, APIs, imports, backups/restores, claim edits, Settings and Admin Mode. Only authorized application update may change it. Never add a hardcoded default PIN; identity display does not authenticate. |
| **B. Startup** | **MISSING** (general reduced-motion CSS exists) | CGHS is active on load; generic page animation is not a one-time startup screen. | Short subtle local/offline animated transition straight to billing; no unnecessary network/loading wait; reduced-motion support; no replay on navigation. |
| **C. Main Government Bill** | **PARTIAL** | Portal parse → `Load Into Bill` and a CGHS sheet exist, but Unit is absent and table is below source panels. Unknown codes stay pending. | CGHS main rows come from portal paste and `Load Into Bill`; preserve exact values and provenance and never invent rows/descriptions/rates/amounts. Hospital PDF is for pharmacy/consumables extraction and reconciliation. |
| **D. Hospital-PDF breakup** | **PARTIAL** | PDF extraction preserves source fields/pages and QC data, but complete visible source detail and Needs Review workflow for every uncertain/unclassified row are not established. | Keep all uncertain items visible/reviewable; retain source text, description, strength/form when present, references, quantity/unit, rates/amounts and page. Verify API, browser and authorized private-source evidence separately. |
| **E. Duplicate/rate policy** | **PARTIAL** | Manual duplicate approval, source rows, per-row rates/amounts, summed quantities/actual amounts, undo/history exist. Different-rate rows can be manually approved as a generic `user`; no Owner · Admin authorization check was found. Current Railway label is `Multiple source rates — see item details`. | Never auto-consolidate differing-rate rows. Manual differing-rate consolidation only after identity confirmation and explicit Owner · Admin approval. Preserve children and source sums; never average or imply one rate × combined quantity. Exact label `Multiple Source Rates — See Details`. Block distinct strength/formulation/pack/unit/department/payer identities. |
| **F. CGHS two-part workflow** | **PARTIAL** | Portal main `bill_rows` and hospital-PDF department `line_items` remain separate; mapped annexure logic avoids double-counting. | Preserve portal → `Load Into Bill` as CGHS main-row source and hospital PDF as pharmacy/consumables extraction/reconciliation. Validate both together and keep unknown/unmapped evidence for review. |
| **G. Railway workflow** | **PARTIAL** | Railway is PDF-driven and separated from CGHS. Existing consolidation applies approved decisions; no exact automatic quantity path or owner-only approval exists. The extraction schema has no distinct currency field. | Automatic consolidation only within the same active bill with same approved Railway code, compatible normalized description, department, payer group, unit, applicable strength/formulation/pack, source rate and verified currency. Sum source quantities/actual amounts; retain rate, all child rows/references, audit and undo. Conflicts/missing evidence stay separate for manual review. Never use CGHS code/mapping. |
| **H. Progress** | **PARTIAL** | Eight broad informational states are based on presence/mapping/saved ID, not a validated attention-state model. | Explicit progress for procedures, investigations, ward charges, pharmacy/consumable subtypes, duplicate review, reconciliation and final-PDF attention. Do not equate saved with reviewed/approved. This is separate from A–M Group H. |
| **I. Acceptance evidence** | **PARTIAL — full acceptance NOT ESTABLISHED** | Historical tests cover selected synthetic API/static paths. No browser, private-PDF or exact-HEAD Windows evidence. | `tests/acceptance/OWNER_POLICY_ACCEPTANCE_SPEC.md` defines 21 proposed exact cases. None has been implemented or run. Preserve evidence-family boundaries. |

### J.2 Resolved consolidation and output boundaries

1. **Different source rates:** never merge automatically. A manual merge is allowed only when the item identity is confirmed and Owner · Admin explicitly approves. Strength, formulation, pack, unit, department and payer-group conflicts block any merge. Preserve every source row, reference, quantity, rate, amount and child detail; sum quantity/actual amount only; never calculate an average or one rate × combined quantity. Show exactly `Multiple Source Rates — See Details`. Undo restores effective source rows while retaining decision history; revisions preserve both states.
2. **Railway exact-match automatic path:** same active Railway bill; same approved Railway code; compatible deterministically normalized description; same department and payer group; same unit; same applicable strength/formulation/pack; same source rate and verified currency. Sum source quantities and actual source amounts, retain common rate/source evidence/references/audit/undo. Any mismatch or missing/unverified field stays separate for manual review. The only automatic-consolidation path approved in this decision is this Railway path. Never use CGHS codes/mappings in Railway. Current data has no distinct row-currency field; fail closed unless bill/source currency is verified or a separately approved and tested INR source contract establishes it.
3. **Owner identity/startup:** fixed `Vishal Chauhan` / `OWNER · ADMIN` shell identity; application-update-only identity change; no default PIN. Short, local animated transition directly to billing; reduced motion respected; no replay or unnecessary delay.
4. **Workflow/output:** CGHS portal paste → `Load Into Bill` supplies main rows; hospital PDF supplies pharmacy/consumables extraction/reconciliation. Railway main rows come from hospital PDF with automatic extraction and Railway-only code matching. Preserve uncertain items and never invent source values. Both outputs target familiar HFOS Final - Bill presentation without asserting official submission compliance.

### J.3 Evidence and test-design status

Historical run ledger (not rerun for this update): mixed project suite **361 passed / 49 skipped / 0 failed** in **43.09 s**; synthetic A–M **21 passed / 1 failed / 22 total** in **12.24 s** (Group H static probe is MISSING / UNVERIFIED); private selection **1 passed / 49 skipped** in **1.34 s**; focused J/K **2 passed / 20 deselected** in **1.79 s**. Browser E2E and exact-HEAD Windows build were **NOT RUN**. Five required private PDFs and `PROJECT_INPUT_AUDIT.md` were absent; no private-PDF regression ran. No live CGHS portal contract, Railway production-rate/currency contract, official-form parity or submission readiness is established.

`tests/test_duplicates.py::test_different_rates_preserved_and_flagged` supports manual source-preserving merge behavior, not Owner · Admin authorization or automatic consolidation. `tests/test_railway_corrections.py::test_railway_duplicates_merge_only_when_approved` is manual approval coverage. The 21 policy cases are design only; they are not executable or part of the A–M counts. `tests/acceptance/test_adversarial_a_m.py` and its Group H assertion are unchanged.

### J.4 Implementation gate

The owner-approved policies are recorded; do not ask the owner to re-decide them. **Do not change application code until the owner explicitly approves implementation.** After that gate is opened, add/run the proposed cases as a distinct test family, preserve Group H and report browser, private-source and Windows-package evidence only if actually run. The familiar HFOS Final - Bill layout remains a presentation goal, not an official compliance claim.

### J.5 Dated provenance and delivery correction — 2026-12-16

The original audit/review reference remains **2026-12-11 UTC**. This blueprint's documentation content was refreshed at the sandbox-clock reading `2026-12-16T12:16:29Z` UTC / `2026-12-16T17:46:29+05:30` IST; this is not a test-run timestamp.

The application source actually inspected remains local commit `8a593f21aecc1c0c19af92b4580688d7a09f467e`. The prior documentation-only publication was commit `eb73076347d5ba9bd29638d0a7f723fd6db054a5`, parented by `0f489850fcd08890244435736912903f4df4f500`. That documentation commit did not include the local application commit. At the pre-correction remote check, target branch `arena/fc407af1-govclaim-studio` was at `401f89eff524c930aefbf1904836997f6398fa14` (parent `eb73076347d5ba9bd29638d0a7f723fd6db054a5`; only `BUILD_INFO_WINDOWS.txt` changed in that intervening commit). The audited application commit is not an ancestor of that remote HEAD, so source presence/synchronization is not established.

Accordingly, this blueprint describes the audited local snapshot only. It makes no claim of remote application synchronization, release parity, or current remote application verification. The owner-approved requirements in this blueprint remain future behavior, not implemented capabilities. Historical counts and verification limits were not rerun or changed by the documentation update. Supporting ledger/README/manifest status is recorded in `AUDIT_COMPLETION_DOSSIER.md` §K; the local manifest is not refreshed for these corrected document hashes.
