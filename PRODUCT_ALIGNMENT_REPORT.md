# Product Alignment Report — HFOS v5.0 ↔ GovClaim Studio

**Status: STEP 5 — PROPOSED CHANGES. Awaiting owner approval. No application code has been edited yet.**

Sources compared:

| Side | Artifact | Facts |
|---|---|---|
| HFOS v5.0 (canonical) | `Source_Code/CGHS_Billing_Suite_Pro.html` inside `HFOS_v5.0_SOURCE_CODE_FOR_NEW_GITHUB_REPO.zip` → located as `HFOS_v5.0_Part4.zip` on the connected Google Drive, extracted to `hfos_reference/` | 3,148,174 bytes · 19,909 lines · sha256 `c0b9af7d351d61a34f775d9d81a1b689af6a64ab9793b82f2e4436b665774a44` |
| GovClaim Studio (current) | `app/static/index.html` (3,148 lines) + `app/server.py` (2,261 lines) + `app/*` engines, branch `arena/fc407af1-govclaim-studio` | 4 pages (cghs / railway / saved / settings) · suite baseline 300 passed · 49 skipped · 0 failed |

HFOS is a single-page CGHS-only billing app (tabs: Dashboard, New Bill, Saved, Reports, Settlement, Local Rates, Settings, Security). GovClaim is a two-scheme (CGHS + Railway) encrypted local app with a document-extraction backend. The comparison below is behavior-by-behavior.

---

## 1. Parity matrix

Status vocabulary: **IMPLEMENTED** (GovClaim has it, keep) · **PARTIAL** (exists in different shape) · **LOST** (HFOS had it, GovClaim never ported it) · **NEVER** (GovClaim never had it) · **AHEAD** (GovClaim is better than HFOS) · **DO-NOT-RESTORE** (deliberately excluded).

### 1.1 Bill entry & calculation

| Behavior | HFOS v5.0 | GovClaim now | Status | Target action |
|---|---|---|---|---|
| Portal paste parser — positional **9-column** layout (`code=cells[1], cost=cells[3], qty=cells[5], adj=cells[7], total=cells[8]`), **5-column** fallback, header-map detection, `adjFactor` % normalization | `parsePastedText()` | Header-detect parser in `app/portal.py`; **no** positional 9-col/5-col branches, **no** adjFactor | **LOST** (never ported) | Restore the positional branches + adjFactor in `app/portal.py` (additive; existing evidenced-lines/corrections behavior kept byte-exact) |
| **Load Into Bill** — parsed rows land in an editable bill sheet | `btnParse` → `state.rows` → `renderBillSheet()` | Parse → read-only preview table + draft review; rows never become editable bill lines | **NEVER** | Restore: "Load Into Bill" puts resolved rows into the workspace sheet |
| Bill sheet columns `Code \| Particular \| Rate \| Qty \| Amount \| ×` with per-row status flags (Not Found / OCR? / Mismatch / Invalid Qty / Dup) | `renderBillSheet()` | No bill sheet exists anywhere | **NEVER** | Restore per spec: `Code \| Particular \| Rate \| Quantity \| Amount \| Department \| Action` |
| Row computation: rate from master/local, qty validation, `amount = rate × qty` derived (never typed), portal-amount mismatch flag | `computeRow()` (client JS) | Bill-level finance checks exist in `app/extraction` (reconcile) and portal-vs-hospital conflict; **no per-row computation** | **PARTIAL** | New server compute endpoint (Decimal) — UI never computes money |
| Rate resolution chain: master catalogue → local rates → **local rate 0 = portal rate passthrough** | `lookupCode()` / `masterRateOf()` / `getRateAndParticular()` | Same semantics server-side: catalogue match tiers (`app/rates.py`), `app/local_rates.py` (rate 0 = pass-through), admin overrides | **IMPLEMENTED** (server-side) | Expose per-row through the compute endpoint |
| OCR/typo code variants suggested when exactly one variant resolves (amber "verify" flag) | `generateOcrVariants()` | Not present for bill codes | **NEVER** | Restore **as candidate-with-source only**, never auto-applied (spec: never invent) |
| CGHS priority ordering of rows | `applyPriorityOrder()` + **hardcoded** `PRIORITY_CODES=['CC001','WC001','CN002']` | None | **NEVER** | Restore ordering **data-driven** (config/data list, empty default) — no hardcoded defaults per spec |
| `numberToWords(total)` printed on bill | client `numberToWords()` | `amount_in_words` is a pass-through input field | **PARTIAL** | Compute server-side from the Decimal total |
| Amount mismatch: computed vs portal amount per row | amber flag in `computeRow()` | `portal_total_vs_hospital_service` conflict at bill level | **PARTIAL** | Keep bill conflict; add per-row flag in sheet |

### 1.2 Duplicates & consolidation

| Behavior | HFOS v5.0 | GovClaim now | Status | Target action |
|---|---|---|---|---|
| Same-CGH-code entered twice → merge-quantities / keep / edit dialog | `handleDuplicateCodeEntry()` | Not for procedures | **NEVER** | **Tool A — Same Procedures** (code, description, aliases; merge quantities / keep / edit) |
| Pharmacy merge: never merge different strengths/formulations/units | weaker in HFOS (no strength concept) | `app/duplicates.py`: strength/form/pack extraction, scoped groups, reversible user-approved merges, server re-validation | **AHEAD** | Keep as **Tool B — Pharmacy** |
| Consumables consolidation with explicit user approval | basic | Same `duplicates.py` engine, decisions stored, originals preserved | **AHEAD** | Keep as **Tool C — Consumables** |
| Cross-bill duplicate detection (BPLIP, bill no, package-code signature across saved bills) | `findDuplicates()` over `state.billsIndex` | None | **NEVER** | Restore as save-time check reusing `storage.list()` |
| In-bill exact-duplicate + code-repeated flags | `markDuplicates()` | None (bill sheet doesn't exist) | **NEVER** | Restore with the sheet |

### 1.3 Validation & safety

| Behavior | HFOS v5.0 | GovClaim now | Status | Target action |
|---|---|---|---|---|
| Mandatory fields **block** save/PDF with focused list | `verifyBill()` + `missingMandatoryFields()` | `generateFinalBill` validates critical review items; Railway has `validate_final_railway()` blocking | **PARTIAL** | Sheet-level validation strip; keep Railway blocking exactly as-is |
| D.O.D before D.O.A rejected (`getStayInfo`) | yes | Not present (dates extracted, not ordered-checked) | **NEVER** | Restore server + UI |
| Row statuses block/warn (NOT FOUND, CALC ERROR…) | red/amber cells | Extraction finance checks cover hospital-PDF items | **PARTIAL** | Compute endpoint returns the same status vocabulary |
| Originals never overwritten; corrections separate + reversible | audit log, edit revisions | **AHEAD**: acceptance A08/A09 (reason + undo), evidence lines, source conflicts | **AHEAD** | Keep; add HFOS-style "Editing …" banner only |

### 1.4 Drafts, editing, output

| Behavior | HFOS v5.0 | GovClaim now | Status | Target action |
|---|---|---|---|---|
| Auto-save draft + **Restore Last Draft** + unsaved-changes guard | `draftBar`, `hasUnsavedChanges()` | Manual "Save draft" only | **LOST / NEVER** | Restore (debounced save via existing `POST /api/claims`) |
| Edit saved bill in place, banner, revision counter | `enterEditMode()` | `openClaim()` reopens into the form; corrections keep audit | **PARTIAL** | Add edit banner; reopen flow already works |
| Save & Download PDF / Preview / Save-as / **Print** / Save Only | 4 client buttons (pdf-lib) | Preview Standard Bill · Preview Draft PDF · Save draft · Finalize Draft PDF (server `pdfgen`, DRAFT watermark) | **IMPLEMENTED** (server-side is stronger) | Bottom bar per spec: **Save · Preview PDF · Print** (Print = `window.print()` of preview) |
| Keyboard: Enter → next field; Ctrl+S save, Ctrl+Enter PDF, Ctrl+P print, Alt+1-9 views, Ctrl+K search, Ctrl+F2 dup, Ctrl+Shift+X clear | `bindKeyboardFlow()` + `bindShortcuts()` | **0 `keydown` handlers in the entire UI** | **NEVER** | Restore (workspace-scoped subset of the above) |

### 1.5 Navigation & layout

| Behavior | HFOS v5.0 | GovClaim now | Status | Target action |
|---|---|---|---|---|
| One central bill workspace (patient top → sheet → actions) | `view-newbill` | 4 stacked full pages; CGHS page = 12 sequential cards | **DIFFERENT** | **Restructure per spec** (section 3) |
| Scheme selector CGHS / Railway inside one workspace | n/a (CGHS-only) | Two separate pages, hard-separated | **DIFFERENT** | Segmented selector; scheme isolation (stores, tests) unchanged |
| Saved Bills reachable without leaving the workflow | tab switch | Separate page (leaves workflow) | **NEVER** | Slide-over drawer from the workspace (+ keep `page-saved` for direct nav) |
| Bill Progress (patient / procedures / pharmacy / consumables / other depts / code mappings / finance / PDF readiness) with **click → jump** | `statusSummary` + `validationPanel` (weaker) | Draft-review card lists issues; no progress model, no jumps | **PARTIAL** | **Tool F** with `scrollIntoView` jumps inside the same bill |
| Live standardized Government Bill preview | client PDF preview of its own format | Button → PDF built from the **saved** claim (`build_standard_bill`) | **PARTIAL** | Live side preview (Sections A–E) that updates with edits, via new preview endpoint |
| Two CGHS sources clearly identified (portal paste vs hospital PDF) | rows tagged `source: 'hospital-bill'` (paste only; no PDF intake) | Separate labelled cards + `source_conflicts` + evidence lines | **AHEAD** | Keep semantics; re-layout into the workspace's two labelled source panels |
| Right-side compact Tools panel (A–E) | n/a | None (tools are cards down the page) | **NEVER** | Build per spec |

### 1.6 Rates & lookup

| Behavior | HFOS v5.0 | GovClaim now | Status | Target action |
|---|---|---|---|---|
| Local Rates: rate 0 → source rate; non-zero → fixed; add/search list | `view-rates` + banner | `app/local_rates.py` + Settings card, same semantics, per-scheme | **IMPLEMENTED** | Keep data/semantics; add **name+rate auto-populate on code entry** |
| Code lookup showing **source** (master / local / approved-mapping) with tiers exact → normalized → alias → lexical candidates | implicit in `lookupCode` (master/local only) | `search_catalogue`, `/api/crosswalk/search`, `rates.match_item` 4 tiers, Railway candidates | **PARTIAL** | **Tool E — RAG Code Lookup**: one endpoint composing these, scheme-scoped, shows source, **never invents, never computes money** |
| Railway: user enters **only code + qty**; particular/approved rate/dept retrieved; candidate selector on multiple matches; no record → ask to create/approve; mappings persist | n/a (HFOS is CGHS-only) | Backend retrieval exists (match tiers, custom codes, rate mappings, corrections/voids); **no code+qty entry sheet** | **PARTIAL** | Sheet row entry flow with candidate picker wired to existing endpoints |
| **Rate padlock** on master codes, `rateLock` setting | `isRateLocked()` padlock UI | Admin-gated override approval (server, session PIN) | **DO-NOT-RESTORE** (padlock) | **No per-row locks in the UI**; keep server-side override approval (existing security tests stay green) |
| Dashboard KPIs/charts, Reports (xlsx/csv), Settlement module, Security&Sync view, activity/error log UI, backup scheduler UI | full tabs | Not present | **DO-NOT-RESTORE** | Spec removes competing dashboards / analytics / per-tool pages |
| Client-side pdf-lib, PDF.js, SheetJS, Hinglish strings, hardcoded defaults (`BPL-ICR-` prefix, priority codes, `rateLock` default on) | bundled | Server `pdfgen` + extraction; English UI | **DO-NOT-RESTORE** | No HFOS bugs/hardcoded defaults copied |

---

## 2. Lost behaviors to restore (HFOS → GovClaim)

Numbered for implementation tracking:

1. Positional **9-column** and **5-column** portal paste parsing + `adjFactor` normalization (inside `parsePortal` path).
2. **Load Into Bill** — parsed rows become editable sheet rows.
3. Bill sheet grid with per-row status flags; amount derived, never typed.
4. Per-row rate/particular resolution incl. **local-rate-0 → source-rate** passthrough (server, Decimal).
5. Same-code **merge-quantities / keep / edit** dialog for procedures (Tool A).
6. Cross-bill duplicate detection (BPLIP / bill no / code signature) at save time.
7. In-bill exact-duplicate and code-repeated flags.
8. Mandatory-field blocking + red/amber row statuses surfaced in a validation strip.
9. **D.O.D ≥ D.O.A** stay validation.
10. `numberToWords` computed from the Decimal total.
11. Auto-save draft + **Restore Last Draft** + unsaved-changes guard.
12. Edit-mode banner on reopened bills.
13. Keyboard flow (Enter-to-next) + workspace shortcuts (Ctrl+S / Ctrl+Enter / Ctrl+P / Ctrl+K).
14. CGHS priority ordering — but **data-driven**, not hardcoded.
15. OCR-variant code suggestions — **candidates only**, amber, source shown, never auto-applied.

Explicitly **not** restored: dashboard, reports, settlement, security-sync tab, rate padlocks, Hinglish copy, hardcoded defaults, client-side PDF/xlsx libraries.

---

## 3. Proposed UI (for approval)

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Nav: [ Bill Workspace ]  [ Saved Bills ]  [ Settings ]                  │
│ Scheme: ( CGHS | Railway ) ← segmented selector, isolation unchanged    │
├──────────────────────────────────────────────────────────────────────────┤
│ PATIENT & BILL DETAILS (top, compact grid — 11 primary fields only)     │
│   CGHS also shows two clearly-labelled SOURCE panels:                    │
│     [Source 1 · CGHS Portal paste]  textarea + Parse + LOAD INTO BILL    │
│     [Source 2 · Hospital bill PDF]  upload → extraction → sheet sections │
│   Railway shows ONLY [Source · Hospital bill PDF] (no paste anywhere)    │
├────────────────────────────────────────────┬─────────────────────────────┤
│ BILL-ENTRY SHEET                           │ RIGHT RAIL (compact)        │
│ Code | Particular | Rate | Quantity |      │  Tools                      │
│ Amount | Department | Action               │   A Same Procedures         │
│  · CGHS rows: portal paste / PDF / manual │   B Pharmacy                │
│  · Railway rows: user types Code + Qty →   │   C Consumables             │
│    particular/rate/dept auto-populated     │   D New Code / Correction   │
│    (candidate picker if several matches)   │   E RAG Code Lookup         │
│  · status flags per row (red/amber)        ├─────────────────────────────┤
│                                            │  Bill Progress (F)          │
│                                            │   patient · procedures ·    │
│                                            │   pharmacy · consumables ·  │
│                                            │   other depts · code maps · │
│                                            │   finance · PDF readiness   │
│                                            │   (click → jumps in-bill)   │
│                                            ├─────────────────────────────┤
│                                            │  LIVE Government Bill       │
│                                            │  preview (Sections A–E,     │
│                                            │  updates with edits)        │
├────────────────────────────────────────────┴─────────────────────────────┤
│ [ Save ]  [ Preview PDF ]  [ Print ]     validation strip: n errors …    │
└──────────────────────────────────────────────────────────────────────────┘
```

- **Saved Bills**: slide-over drawer opened from the workspace (open / duplicate-hint / search) — workflow is never left; the existing `page-saved` stays as a direct-nav destination.
- **Settings** (secondary, compact): Hospital profile · **Letterhead & Print** (moved here, already present) · Local Rates · Admin & rate overrides. Nothing security-relevant removed.
- **CGHS flow**: paste → parse (restored 9-col) → **Load Into Bill** → sheet resolves codes/rates → hospital PDF fills patient/dept/finance sections → tools → save → preview/print. Both sources stay labelled and separate; conflicts keep surfacing.
- **Railway flow**: hospital PDF → auto-extract patient/bill/procedures/pharmacy/consumables/dept totals/finance → user enters **code + qty only** → catalogue / Railway local rates / approved custom codes & mappings populate particular/rate/dept → candidate selector on multiple hits → no approved record → prompt to create/approve (never invented) → consolidate → save → preview. No portal paste, ever.
- **Tool E (RAG)**: exact → normalized exact → approved alias → lexical candidates; every hit shows its source; unknown code returns "no record — create/approve?"; lookup never returns computed money (Decimal engine does that elsewhere).
- Removed per spec: competing dashboards, per-tool pages, AI chatbot, CRM/analytics/inventory, complicated configs, code locks, fake rates — GovClaim currently has none of these, so removal = **not reintroducing them** plus flattening the 12-card stack into the workspace above.

### Navigation shape (decision to confirm)

Nav becomes **3 buttons** (`workspace`, `saved`, `settings`) with the scheme selector inside the workspace. This changes two structural tests (`test_navigation.EXPECTED_SCREENS`, `test_ui_static96.test_nav_structure_still_four_buttons`) which will be **updated to pin the new structure** — behavioral and security assertions (portal ids on CGHS, no-portal on Railway, scheme isolation, acceptance A01–A17, private suite) are **not weakened**.

---

## 4. Function → existing backend engine map (no backend replacement)

| Required function | Existing engine / endpoint | Gap to add |
|---|---|---|
| Portal parse + evidence + corrections | `app/portal.py` `parse_portal`, `POST /api/portal/parse` | Additive: positional 9-col / 5-col branches + adjFactor |
| Row compute (rate/particular/amount/status) | `app/catalogue.py`, `app/rates.py` tiers, `app/local_rates.py`, `app/overrides.py`, Railway custom codes | New `POST /api/bill/compute` **composing** these; Decimal via `app/money.py` |
| RAG Code Lookup (Tool E) | `rates.search_catalogue`, `POST /api/crosswalk/search`, local rates, custom codes, approved aliases | New `POST /api/lookup` {scheme, q} → candidates + source (no money) |
| Same-procedure merge (Tool A) | `app/duplicates.py` group/merge/validate + crosswalk aliases | Reuse for procedure code-signature groups |
| Pharmacy / Consumables (Tools B, C) | `app/duplicates.py` (strength/form/pack rules, reversible decisions) | None — wire existing `/api/duplicates/*` |
| New code / correction / void (Tool D) | `app/railway_workflow.py` (`add_custom_code`, `make_correction`, `make_void`), admin overrides | CGHS manual row add (sheet-local + save) |
| Cross-bill duplicates | `app/storage.py` `ClaimStore.list` | New check at save time |
| Validation strip / stay check | extraction `reconcile`, `validate_final_railway`, `standard_bill` | Small row+date validation in compute |
| Live standard-bill preview | `app/standard_bill.py` `build_standard_bill` | New `POST /api/standard-bill/preview` accepting the unsaved draft dict |
| Save / reopen / auto-save | `POST/GET /api/claims` | Debounced auto-save client-side |
| PDF / Print | `app/pdfgen.py` + existing `/pdf/*` endpoints, DRAFT watermark | Print = browser print of preview |
| Letterhead & Print | `/api/settings/letterhead*` | Move panel into compact Settings (already there) |
| Money | `app/money.py` Decimal only | Words helper (Decimal in → words out) |
| Encryption / storage / admin / scheme isolation | `app/crypto.py`, `app/storage.py`, `app/admin.py` | **Untouched** |

---

## 5. Test impact & verification plan

**Kept green, untouched:** security tests, acceptance A01–A17, preservation + private suites, portal-workflow evidence tests, Railway no-portal tests (A13), scheme-isolation tests, duplicates/rate-matching/standard-bill tests, `.gitattributes` / input-manifest pins.

**Updated (structure only, not weakened):** `test_navigation.py` screen list, `test_ui_static96.py` nav-buttons assertion, `test_screen_separation.py` selectors — retargeted to the new workspace structure with equivalent or stronger assertions (e.g. sheet columns present, scheme selector present, railway-has-no-paste still asserted).

**New tests:** static asserts for workspace/tools/progress/preview structure; API-flow tests for **both task lists**; lookup source/no-invention tests; cross-bill duplicate tests; stay-validation tests; 9-col/5-col parser branch tests.

**Browser interaction testing: NOT PERFORMED — browser automation is unavailable in this environment.** Both workflows will be verified with static HTML asserts + scripted API flows only; screenshots will be reported as not taken. RAG examples will be captured as request/response evidence.

---

## 6. Files expected to change (after approval)

| File | Change |
|---|---|
| `app/static/index.html` | Major: single workspace, sheet, right rail, drawer, keyboard, auto-save |
| `app/server.py` | New composed endpoints: `/api/bill/compute`, `/api/lookup`, `/api/standard-bill/preview`, cross-bill dup check |
| `app/portal.py` | Additive parser branches (9-col / 5-col / adjFactor) |
| `app/money.py` (or small new helper) | `number_to_words` |
| `tests/*` | Structural updates + new flow/static tests |
| `.gitignore` | Ignore `hfos_reference/`, `google_drive/` (reference material stays untracked) |

**Not changed:** `app/crypto.py`, `app/storage.py`, `app/admin.py`, extraction engines, `app/pdfgen.py` core, `app/standard_bill.py` logic, `requirements.txt`, `.gitattributes`, packaging.

---

## 7. Decisions taken (flag if you disagree)

1. Priority ordering is **data-driven** (no hardcoded code list).
2. OCR-variant suggestions appear only as **candidates with source**, never auto-applied.
3. Nav = 3 entries; scheme selector inside the workspace; `page-saved` retained + in-workflow drawer added.
4. Dashboard / Reports / Settlement / analytics are **not** restored (spec removes them).
5. No per-row rate padlocks; server-side admin override approval stays (security posture preserved).
6. Amount in words computed server-side from the Decimal total.
7. HFOS archive located as `HFOS_v5.0_Part4.zip` (Drive) — canonical file name inside matches the spec exactly (`Source_Code/CGHS_Billing_Suite_Pro.html`).

---

## 8. Workflow verifications, RAG evidence, tool results, final test run

*Status: CGHS-first increment implemented and verified at API/static level (2026-12-15). Railway flow, tools A–F panel and browser walk-through remain pending — this report pauses here for owner review before the next increment, as agreed.*

### 8.1 CGHS workflow verification (API flow — performed)

Browser automation is unavailable in this environment, so the CGHS task list was verified end-to-end against the real HTTP server (static asserts for the UI layer). The exact flow run (synthetic fixtures, no real patient data):

| Step | Action | Result |
|---|---|---|
| 1 | `GET /api/health` | `status: ok` |
| 2 | `POST /api/portal/parse` with a SYNTHETIC **9-column positional** paste (no header row) | `parsed`, 2 rows — `CN001`, `SRV999`; positional indices code=1/cost=3/qty=5/adj=7/total=8 applied; `source_text` byte-exact |
| 3 | `POST /api/bill/compute` ("Load Into Bill") with the parsed rows | `CN001` → **OK**, particular `Consultation OPD` (catalogue), rate `350.00` (`portal_source`, reference rates attached), amount `350.00`; `SRV999` → **CODE NOT FOUND**, particular `""`, rate `None` — *nothing invented*; totals `350.00` + `Three Hundred Fifty Rupees Only` |
| 4 | `POST /api/claims` with `bill_rows` + `portal_raw` | `201 saved` |
| 5 | `GET /api/claims/cghs/<id>` (reopen) | `bill_rows` restored byte-faithful (2 rows); `portal_paste.raw_text` byte-exact |
| 6 | Re-run `POST /api/bill/compute` on the restored rows | Identical totals (`350.00`) — recompute-on-open verified |
| 7 | Unknown code `CNOO1` (letter-O typo) | **CODE NOT FOUND** + candidate `CN001` suggested with its particular — candidate only, never auto-applied |

Additional CGHS flows covered by tests (below): header-layout parse still preferred when a header exists; 5-column positional; pipe-separated split; legacy headerless fallback unchanged; local fixed rate wins over portal rate; local rate 0 → pass-through to portal rate; rate-pending when no approved rate exists; invalid qty / invalid rate / amount-mismatch flags; adjustment factor (50% → billed qty halved); user row-rate precedence; save/reopen of `bill_rows`; malformed `bill_rows` → 400; CGHS/Railway scheme isolation of codes.

**Reopen/edit/save (UI layer):** statically asserted only — `openClaim` restores `c.bill_rows` into the sheet and triggers a live recompute; `GCSX.saveDraft` re-sends `bill_rows` with the CGHS payload; `collect()` also carries `bill_rows`. Not clicked in a browser (constraint).

**Keyboard nav:** sheet implements Enter (code → qty, qty → recompute) and delegated change/click handlers — static-asserted, not typed in a browser.

### 8.2 Railway workflow verification

**Not performed in this increment** — the owner approved CGHS first (`approve_cghs_first`, 2026-12-15); Railway sheet flow (hospital-PDF → code+qty → catalogue/local lookup, no portal paste) is the next increment after review. Existing Railway behaviour is untouched and its suite remains green (49 skipped items include the no-sample Railway guards, reported as *skipped*, never as passed).

### 8.3 RAG / code-lookup evidence (performed — engine level)

The retrieval path exercised by the sheet (`app/billsheet._resolve`, approved sources only):

| Request (code) | Tier hit | Response |
|---|---|---|
| `CN001` + portal rate `350.00` | exact → catalogue | particular `Consultation OPD`, rate `350.00` (`portal_source`), `reference_rates` = {rate_non_nabh, rate_nabh, rate_super_speciality}, note: *base-rate column unconfirmed — source (portal) rate used* |
| `CN001`, no rate | exact → catalogue, no rate anywhere | **RATE PENDING**, particular + reference rates returned, amount `None` (no invented value) |
| `LOC-FIX` (Local Rates, fixed `25.50`) | exact → Local Rates | rate `25.50` (`local_fixed`) beats the row's portal rate `54.30` |
| `LOC-PASS` (Local Rates, `0`) | exact → pass-through | rate = row's portal rate `54.30` (`local_passthrough`); without a portal rate → RATE PENDING (never `0.00` by default) |
| `ZZZ999` | no tier | **CODE NOT FOUND**, particular `""`, rate `None`, candidates `[]` |
| `CNOO1` (O↔0 OCR typo) | lexical variant candidates | **CODE NOT FOUND** (typed code kept) + candidates `[{code: CN001, particular: Consultation OPD}]` — suggestion only |

Every lookup shows its source tier (`user` / `override` / `local_fixed` / `local_passthrough` / `portal_source` / `catalogue`); no response ever fabricates a name or a rate; all money flows through `money.parse_money` / `quantize_paise` (Decimal), with `number_to_words` formatting the already-computed total only.

### 8.4 Tools A–F panel

**Not yet implemented** — pending the next increment after owner review of this sheet foundation (same pause point as Railway). The engine mapping for A–F remains as specified in §4.

### 8.5 Browser results

**NOT PERFORMED.** Browser automation is unavailable in this environment; no screenshots exist and none are claimed. UI verification = static asserts over `app/static/index.html` (ids, column order, wiring, print CSS, no rate locks) + JS syntax check of all 6 script blocks via `node --check`. A manual browser pass on the owner's machine is the remaining acceptance step.

### 8.6 Final test run (performed)

```
.venv/bin/python -m pytest tests/ -q
327 passed, 49 skipped, 0 failed  (31.9s)
```

- Baseline before this increment: **300 passed / 49 skipped / 0 failed**; new file `tests/test_bill_sheet.py` adds **27 tests, all passing** (27 = 327 − 300).
- The 49 **skipped** are pre-existing environment-dependent tests (bundled OCR engine absent, etc.) — reported as skipped, never as passed.
- New coverage: positional 9/5-col + pipe parser branches with byte-exact evidence; header-path preference; legacy fallback preservation; compute statuses (OK / CODE NOT FOUND / RATE PENDING / INVALID QTY / INVALID RATE / AMOUNT MISMATCH); OCR-candidate-only suggestion; local fixed/pass-through; user rate override; adjustment factor; `number_to_words` pins (Indian numbering incl. lakh/crore/minus); API validation (400s, scheme guard); `bill_rows` save/reopen/resend + malformed → 400; Railway save unaffected; sheet UI statics (columns, wiring, print, **no `rateLock`/padlock anywhere**).
- JS: all 6 `<script>` blocks pass `node --check`.

### 8.7 Limitations (honest)

1. No browser run (constraint) — UI behaviour beyond static asserts is unverified until manually exercised.
2. The catalogue's **base-rate column remains unconfirmed** (`rates.BASE_RATE_COLUMN = None`) — catalogue rows therefore bill at the row's **portal (source) rate** with the three printed reference rates attached and an explicit note; no single list rate is invented. Confirming the official column is still an open blocker.
3. No real CGHS portal sample exists — parser fixtures are SYNTHETIC and make no claim about the real portal's field formats (existing project-wide caveat).
4. Railway flow, tools A–F, and the in-sheet live standard-bill preview are the next increments, after review.
5. Windows EXE build remains backup-only; no release was published for this increment.

### 8.8 Files changed in this increment

| File | Change |
|---|---|
| `app/portal.py` | HFOS positional 9-col / 5-col branches (headerless only, code-like gate); `looks_like_code`; `splitLine` pipe fallback; `adj_factor` column on header + fallback rows |
| `app/billsheet.py` | **new** — `compute_rows` / `compute_row`, OCR-variant candidates, `normalize_adj_factor`, approved-source resolution chain, Decimal-only money, statuses |
| `app/money.py` | `number_to_words` (Indian numbering port; formatting only) |
| `app/models.py` | `ClaimDocument.bill_rows` field (persisted with the draft) |
| `app/server.py` | `POST /api/bill/compute` route + handler (`self.ctx` catalogue per scheme); `build_claim` accepts `bill_rows`; Phase-7 omit-rule branch extended to `bill_rows` |
| `app/static/index.html` | Bill entry sheet card (Code\|Particular\|Rate\|Quantity\|Amount\|Department\|Action) + validation strip + totals/words; `Load Into Bill` + `+ Add Row` + Print buttons; `@media print` sheet; sheet engine (compute/delegated events/Enter flow); `GCSX` sheet API; `GCSX.saveDraft` + `collect()` ship `bill_rows`; `openClaim` restores + recomputes |
| `tests/test_bill_sheet.py` | **new** — 27 tests (see §8.6) |
| `PRODUCT_ALIGNMENT_REPORT.md` | this §8 |

Untouched by design: encryption/storage, extraction, duplicate guards, scheme isolation, all existing endpoints, and every existing test (0 modified).

---

## Round 2 — saved-bill revisions, HFOS parser parity, UI verification

### 8.9 Saved-bill revision behaviour (implemented)

Restored the HFOS edit-a-saved-bill workflow end to end:

| Behaviour | Result |
|---|---|
| New bill (no `claim_id`) → one claim, `revision = 1` | ✅ implemented + tested |
| Open preserves claim id; save with `claim_id` updates the SAME claim | ✅ implemented + tested |
| `revision` increments by 1 on every re-save | ✅ (`revision` + `created_at` added to the 201 response) |
| Original `created_at` and claim reference unchanged | ✅ asserted byte-stable across re-saves |
| Previous revision + audit history retained | ✅ `revision_history[] = {revision, saved_at, snapshot}` (snapshot strips its own history — no nesting) |
| Saved Bills shows ONE entry on repeated saves | ✅ asserted (list endpoint, 3-save test) |
| Fields absent from the payload keep their stored values (Phase-7 generalize) | ✅ duplicate decisions, rate mappings, bill rows, patient, … |
| `status` never reset by a data save | ✅ preserved from the stored claim |
| Unknown `claim_id` / `claim_id` from the OTHER scheme → fresh claim | ✅ scheme isolation asserted (the CGHS document stays untouched) |
| Explicit clears still work (e.g. empty `bill_rows`, empty `portal_raw`) | ✅ key presence = deliberate decision |
| Save-as-New as a separate deliberate action | ✅ **no accidental duplicate path**: the UI sends `claim_id` only via `claimIdFor`; **＋ New claim** clears the current ids + carried sheet/decisions; no `saveAsNew`/`Save as New` control exists anywhere in the shipped page |

UI wiring (static-verified): `GCSX.saveDraft` now sends `claim_id: claimIdFor(scheme)`; the New-claim handler clears `dupState.claimId` / `rateState.claimId` / `rwState.claimId` + carried decisions/mappings/sheet rows so the next save creates a new claim instead of updating the previous one.

**Regression:** `tests/test_saved_bill_revisions.py` — the 10-step flow (create → record id → open → change qty → save → same id → revision +1 → one Saved Bills entry → previous values + history → restart & reopen on the same data directory), plus third-save history growth, cross-scheme isolation, unknown-id, omitted-keys preservation, legacy document defaults, and the UI statics. **8 tests, all passing.**

### 8.10 Portal parser compatibility (verified against the HFOS source)

`app/portal.py` was reworked to the canonical HFOS functions extracted from `hfos_reference/Source_Code/CGHS_Billing_Suite_Pro.html` (`splitLine`, `normalizeCell`, `looksLikeHeaderCell`, `detectHeaderMap`, `HEADER_ALIASES`, `looksLikeCode`, `guessRowFromCells`, `parsePastedText`): exact 5-field alias lists, the tab → 2+ spaces → pipes fall-through with per-cell normalization, the header rule (code ∧ cost|qty|total), positional ≥9 → (1,3,5,7,8) and ==5 → (0,1,2,3,4) built unconditionally with the code-like gate, the single-space guess fallback, S.No/`no.` skip, and the OCR substitution set.

**Parity harness:** `tests/test_hfos_parser_parity.py` contains a line-by-line **transcription of the real HFOS parser** (`_hfos_parse`, floats on purpose) and compares it field-by-field (Decimal vs IEEE-754 float, amounts to the paisa) against ours on SYNTHETIC fixtures:

| Fixture / property | Result |
|---|---|
| Header paste (Code\|Description\|Qty\|Rate\|Amount) | ✅ parity (2 rows, portal total 355.00) |
| HFOS-style header with Adj Factor column (50%) | ✅ parity; 250.00 × (2 × 50%) = 250.00 |
| Positional 9-column | ✅ parity (120.00 / 3 / 100% / 360.00) |
| Positional 5-column | ✅ parity (45.00 / 4 / 180.00) |
| Tab-separated data (≥5 cells — the HFOS fall-through keeps tabs only then; both parsers reject shorter tab lines identically) | ✅ parity |
| Pipe-separated | ✅ parity |
| Adjustment-factor column (N%, plain, >1, bad, 0) | ✅ parity at normalize level; divergence at compute: ours flags `INVALID QTY` for ≤0 instead of silently multiplying the row away |
| Code-like validation (non-code / `??` / short serials) | ✅ both produce no row; GovClaim retains the line as evidence, HFOS moves it to `skipped` |
| Unknown / separator / S.No lines never become rows | ✅; GovClaim additionally retains separators as evidence (HFOS pre-filters them silently) |
| Duplicate code detection | ✅ **added to `compute_rows`**: every repeated code keeps its own row and price and is flagged as an issue — never silently merged like HFOS `handleDuplicateCodeEntry`; HFOS also distinguishes exact-dup vs code-repeat (`markDuplicates`), ours flags any repeat (superset) |
| Source-portal-total vs calculated-amount warning | ✅ `AMOUNT MISMATCH` (integer-round differs, ±0.009 self-check — same thresholds as HFOS `computeRow`) |
| OCR suggestions | ✅ `generateOcr_variants` byte-identical to HFOS `generateOcrVariants` for every probe (candidates only — never auto-applied, a deliberate divergence) |
| Decimal engine, no float errors | ✅ 4.70 × 3 = **14.10** (float gives 14.0999…), 50% adj → **7.05**, 0.10 × 3 = **0.30** — asserted |
| No silent row loss | ✅ every non-header, non-separator line of every fixture appears in rows or unrecognized (invariant test) |

**Deliberate divergences (documented, never silent):** duplicates retained+flagged vs HFOS merge; non-code/S.No/separator lines retained vs dropped; digit-only codes (4–12 digits, HSN-style e.g. 30049099) retained by a `_gate_pass` superset vs HFOS skip — still never priced without an approved source; header missing columns → flag/pending vs HFOS 0/1 defaults; OCR candidates only vs auto-correct; adj ≤ 0 flagged vs coerced; mismatch ±0.009/integer-round identical; header first-match-wins (HFOS can re-detect per line); data-before-header stays unrecognized (HFOS parses positionally).

### 8.11 Actual bill-sheet UI verification (browser unavailable — API mirror + statics)

**Browser automation is unavailable in this environment — no browser interaction was performed and none is claimed.** `node --check` alone is *not* treated as UI verification. What was performed instead:

1. **API mirror of the exact CGHS preview flow** (paste → Load Into Bill → row fields → manual row → change qty → auto amount → save → open → edit/save → Preview PDF): **11/11 PASS** —
   paste parses 2 rows; Load Into Bill computes rate 350.00 / qty 2 / amount 700.00 / particular resolved; unknown code → `CODE NOT FOUND` + candidates (never invented); manual row prices from an approved Local Rate (12.50); qty 2→5 → bill_qty 5.00, amount **1,750.00**, stale portal total correctly flagged `AMOUNT MISMATCH`; save → rev 1; open preserves id+rows; edit/save → same id, rev 2, history[0] snapshot qty 5; Saved Bills = 1 entry; Preview PDF → 200 JSON envelope whose `pdf_base64` decodes to `%PDF-` (**40,800 bytes, 3 pages**, DRAFT banner, blocking=0); standard-bill JSON 200.
2. **Static wiring asserts** on `app/static/index.html`: `#loadIntoBill` → `loadIntoBill()` → `recomputeSheet()` (POST `/api/bill/compute`); `#addSheetRow` manual rows; delegated sheet events recompute on qty edit (auto amount); `openClaim` restores + recomputes; `GCSX.saveDraft` sends `claim_id`; New-claim clears ids+state; Preview PDF endpoint `GET /api/claims/<scheme>/<id>/pdf/preview`.
3. **JS syntax:** all 6 `<script>` blocks pass `node --check` (re-run after the final edit).

### 8.12 Round-2 final test run (performed)

```
.venv/bin/python -m pytest tests/ -q
349 passed, 49 skipped, 0 failed  (37.4s)
```

- Round-1 total was 327; **+22 new tests** (349 = 327 + 8 revision + 14 parity), 0 failures, 0 modified pre-existing tests except one of *my own* round-1 tests rewritten to the new canonical behaviour (`test_non_codelike_headerless_line_keeps_legacy_fallback` → `…_is_retained_not_dropped`: HFOS gate parity means no row, retained as evidence).
- The 49 **skipped** remain the pre-existing environment-dependent tests — reported as skipped, never as passed.
- New files: `tests/test_saved_bill_revisions.py` (8), `tests/test_hfos_parser_parity.py` (14).

### 8.13 Round-2 limitations (honest)

1. **No browser run** (constraint) — the UI flow was verified through an API mirror + static wiring asserts only; a manual browser pass on the owner's machine remains the acceptance step.
2. `revision_history` stores a full snapshot per revision — audit-simple but storage grows linearly with re-saves (fine for draft volumes; revisit only if a bill is edited hundreds of times).
3. Restart persistence was verified as a **new server instance on the same data directory** (same process), not a cross-process OS restart — files are re-read from disk either way.
4. The digit-code gate superset (4–12 digits) is a documented divergence from HFOS `looksLikeCode`; such rows are retained but still cannot price without an approved source.
5. Round-1 limitations (base-rate column, no real portal sample, Railway/tools A–F next, EXE backup-only) all still apply.

### 8.14 Files changed in round 2

| File | Change |
|---|---|
| `app/portal.py` | HFOS parity rework: canonical `_HEADER_ALIASES`/`_S_NO`, `_normalize_cell`/`_split_cells` fall-through, `_hdr_key`/`_looks_like_header_cell`/`_detect_header_map`, `_guess_row`/`_guess_candidate` (Decimal), header/positional detection + hmap columns, `_emit` gate (`_gate_pass` = HFOS pattern or 4–12 digits), legacy join fallback removed |
| `app/billsheet.py` | duplicate-code flagging in `compute_rows` (retain + issue, never merge) |
| `app/models.py` | `ClaimDocument.revision` (default 1) + `revision_history` (declared — `from_dict` accepts legacy documents) |
| `app/server.py` | `_handle_claim_save`: claim-id update-in-place (same id/created_at, revision+1, history append, generic field-presence preserve, status preserved, cross-scheme/unknown id → new claim); response gains `revision` + `created_at` |
| `app/static/index.html` | `GCSX.saveDraft` sends `claim_id`; New-claim handler clears claim ids + carried sheet/decisions/mappings |
| `tests/test_saved_bill_revisions.py` | **new** — 8 tests (10-step regression + guards + UI statics) |
| `tests/test_hfos_parser_parity.py` | **new** — 14 tests (transcribed HFOS parser + Decimal/OCR/adj/mismatch/no-drop) |
| `tests/test_bill_sheet.py` | 1 test rewritten to canonical gate behaviour (legacy-fallback line is retained, not a row) |
| `PRODUCT_ALIGNMENT_REPORT.md` | this round-2 §8 |
