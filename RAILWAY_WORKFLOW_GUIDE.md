# Railway Workflow Guide (Phase 9.5, Section D)

The Railway flow prepares an **internal consolidated bill** from the
hospital PDF alone. **There is no portal paste step** — the Railway screen
has no portal textarea, no parse button, and the server ignores
`portal_raw` on Railway claims (`portal_paste` stays `null`). The CGHS
portal workflow is untouched and remains CGHS-only.

---

## 1. The 4-step workflow

| Step | What happens |
|---|---|
| **01 Hospital Bill** | Upload the complete hospital bill PDF — patient header, bill summary and department rows are extracted across all pages. Every extracted value stays editable. |
| **02 Department Review** | Dept-wise line items from the PDF. The user-supplied Railway rate CSV import (optional) previews duplicates/conflicts and never auto-resolves them. |
| **03 Codes & Corrections** | Add manual/custom codes, correct rows, void rows, approve duplicate merges — approved records only. |
| **04 Final Bill** | Generates `FINAL — INTERNAL RAILWAY CONSOLIDATED BILL` (`official_format: false`) from approved inputs. |

Nothing is merged, corrected, voided or priced automatically: every
adjustment is an explicit, reasoned, approved record.

---

## 2. Corrections (approved row edits)

`POST /api/railway/workflow/correction`

```json
{"extraction": {...}, "dept_index": 0, "item_index": 2,
 "changes": {"amount": "99.99", "rate": "99.99"},
 "reason": "operator-approved rate correction", "user": "ops"}
```

* **Reason is mandatory** (400 without it).
* Correctable fields: `code`, `description`, `quantity`, `unit`, `rate`,
  `amount`, `payer_category`, `department`. Unknown fields → 400.
* The record stores **both** representations per field:
  `changes[field].original` (extracted value) and `.new` (approved value),
  plus reason / user / timestamp.
* **The extraction snapshot is never rewritten** — evidence stays exactly
  as extracted; the effective view applies corrections in memory for
  consolidation and the PDF prints “corrected (original retained)”.

## 3. Void (safe cancel)

`POST /api/railway/workflow/void`

```json
{"extraction": {...}, "dept_index": 0, "item_index": 2,
 "reason": "ward already billed"}
```

* **Reason is mandatory.** The row **stays in the extraction as
  evidence** — it is only excluded from consolidation totals.
* The void record keeps `original_amount`, reason, user, timestamp and
  `status: voided`; it appears in the PDF’s adjustment history.

## 4. Duplicate merges (approved only)

The Phase 4 exact-identity engine runs on the Railway extraction:

* Analysis never merges anything by itself (`duplicate_decisions` stays
  empty until an operator approves).
* `POST /api/claims/railway/{id}/duplicates {action: "approve",
  candidate_id}` records the merge; blocked groups (different strength /
  formulation / unit) return `409` even when approval is requested.
* Consolidation re-validates every approved decision against a fresh
  analysis — merged lines replace their source rows exactly once
  (`qty` summed, amounts summed, rates reconciled, `rate_difference`
  flagged when source rates disagree).

## 5. Manual / custom codes

`POST /api/railway/custom-codes/add` (also used by the UI’s
**Add New Item / Code** form when *save to list* is on)

* **`rate` and `amount` are required** — a missing rate is a `400` with
  “no default rate is invented”; negative rates are refused.
* `rate: 0` stores `rate_type: pass_through`; `rate > 0` → `fixed`.
* Re-adding an existing code **updates the single row** and appends to its
  history (no duplicate rows).
* Items travel with the claim as `railway_manual_items` with
  `approval: pending | approved`:
  * **approved** → counted in the consolidated bill (marked `A…` row,
    “manual code (approved)”)
  * **pending** → **blocks** final-bill generation with
    `manual_item_pending` until approved or removed
* CGHS claims can never carry Railway workflow fields — the server
  rejects `railway_*` keys on a CGHS save (400).

## 6. The internal final bill

`POST /api/claims/railway/{id}/pdf/final-railway`

**Blocking reasons (409 with `blocking[]`, each with code + message):**
`missing_extraction`, `unresolved_duplicate_candidates`,
`manual_item_pending`, plus the other `validate_final_railway` checks.
Nothing is generated while a blocker exists.

**Success (200)** returns:

```json
{"generated": true,
 "label": "FINAL — INTERNAL RAILWAY CONSOLIDATED BILL",
 "official_format": false,
 "pages": 2,
 "totals": {"source_total": "...", "voided_total": "...",
            "corrected_source_total": "...", "lines_total": "...",
            "merged_total": "...", "manual_total": "...",
            "consolidated_total": "..."},
 "counts": {"lines": ..., "merged_groups": ..., "manual_approved": ...,
            "manual_pending": ..., "voided": ..., "corrections": ...},
 "notices": [...], "warnings": [], "pdf_base64": "..."}
```

Reconciliation identity asserted by tests:
`lines + merged + manual = consolidated_total = corrected_source_total`
— source rows are counted exactly once (no double-counting).

The PDF itself contains:

* the exact label above, `NOT an official Railway submission format`,
  “No Railway portal paste is required or used”, and the production-rates
  caveat (the Semi-Private base-rate column is unconfirmed, so **no
  production rate calculation appears**);
* patient / bill blocks, dept-wise annexures (`M…` merged rows, `A…`
  approved manual rows), financial summary, adjustment history (originals
  preserved), reconciliation warnings and validation notices;
* **never** the draft watermark `DRAFT — RAILWAY FORMAT NOT VERIFIED`
  (that banner belongs to the CGHS draft flow).

Letterhead margins from **Settings** apply to this PDF like every other.

## 7. UI notes

* Railway screen ids: `rwCodesCard`, `rwAddItemBtn`, `rwAddItemForm`,
  `rwMi*` fields, `rwManualRows`, `rwCorrHistory`, `rwRefreshWorkflow`,
  `rwFinalBillBtn`, `rwFinalBillOut`, `rwConsolidatedTotal`,
  `rwDeptRows` (Correct/Void buttons are rendered into the dept table).
* The correction form requires a reason and shows **original vs new**
  values side by side before saving; void prompts for a reason.
* After **Save draft** the UI adopts the returned `claim_id` (each save
  records the next draft version) and refreshes workflow state from the
  server.
* `portal_raw` is never sent for Railway; CGHS keeps its
  `portal:'portalPaste'` mapping unchanged.
