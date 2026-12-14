# PHASE 4 REPORT — Duplicate Detection, Review and Reversible Merge

Branch: `arena/188bdcde-govclaim-studio` · Date: 2026-12-11
Predecessors: `PHASE_1_REPORT.md`, `PHASE_2_REPORT.md`,
`PHASE_2_1_CORRECTION_REPORT.md`, `PHASE_3_REPORT.md`.

---

## 1. Scope and constraints honoured

Implemented (Phase 4 only):

- deterministic duplicate-candidate identification for medicines, injections
  and consumables extracted from hospital bills;
- strict identity safeguards (strength / formulation / concentration / pack /
  unit / payer group) enforced **server-side**, with missing evidence raising
  the review requirement;
- a duplicate review section inside the existing CGHS bill-review workflow
  with the full row display and Approve / Reject / Keep-separate actions;
- correct merge behaviour (separate merged result linked to source rows,
  Decimal/paise aggregation, original rates preserved and flagged, approval
  timestamps);
- undo with full merge/undo history; saved and reopened drafts retain every
  decision and the audit trail; an undone merge is never silently re-applied;
- composite `+` code/reference decomposition with zero financial effect;
- focused tests: 19 distributable (synthetic) + 7 private (real bills).

Deliberately NOT implemented (per brief §8): CGHS/Railway rate calculations,
ward multipliers, final PDF generation, New Empanelment rules, automatic
merging, unrelated modules. The Phase 3 portal-paste workflow and the
Phase 2 extraction engine are unchanged; Railway is untouched. No AI or
unverified model participates in any match, block or merge decision.

## 2. Inspection of composite `+` entries (the five actual bills)

All 7,398 extracted rows were scanned for `+` in codes/descriptions:

| Pattern | Count | Interpretation |
|---|---|---|
| `NAME ++ ( HSN:… ) (PMIS… )` | 7 rows | **reference separator** — decomposes to the name; HSN/PMIS stay in their own reference fields |
| `CODE A + CODE B (ref)` | 2 rows (`COMPLETE BRONCHOSCOPY + BAL/BIOPSY/BRUSH`, one per bill where present) | **multi-reference line** — decomposes to two name parts plus refs (`3012400`, `1674554`/`1690760`) |
| `hr+min` (unit field) | 155 rows | a composite *measurement unit*, not codes — kept verbatim as the row's unit |
| `+` inside `service_code` | 0 rows | not present in these bills (rule implemented anyway) |

For every decomposed line the original billed row is preserved with its
**single qty and single amount**, `financial_split` is always `false`, and
the analysis never modifies the extraction snapshot. Code decomposition and
financial splitting are explicitly distinguished in the UI and in the stored
record. Test evidence: `test_composite_plus_decomposition_never_splits_financials`
(synthetic) and `test_real_composite_bronchoscopy_never_splits_amount`
(real bill, amount 9,900.00 stays single).

## 3. Deterministic matching rules (`app/duplicates.py`)

**Scope.** In scope: rows in pharmacy/consumable departments or whose names
carry a medicine/consumable formulation token. Out of scope (never analysed
as duplicates): consultations, investigations, profiles, room rent,
physiotherapy, packages, procedures, blood-bank and equipment/service rows —
repeated service charges are normal billing. Across the five bills 2,865 of
7,398 rows are out of scope.

**Candidate grouping** — exact equality of
`(department, payer group, base name)` where `base name` is the normalized
uppercase name with strength, pack and formulation tokens removed. Notes:

- normalization preserves decimal points inside numbers (`1.5GM` survives);
- there is **no fuzzy/similar-name matching at all** —
  `SYNTHETIC PARACETAMOL 500MG TABLET` never groups with
  `… TABLET PLUS`;
- the payer group is taken from the **item** (one department can carry both
  `payer` and `patient_payable` rows), so different payer groups and
  different departments are never grouped;
- PMIS, HSN, service codes and rate are **evidence, not identity**: rows
  with different PMIS references group normally (the UI states this), and
  different rates never block a candidate — they are displayed and preserved.

**Within-group classification** (pairwise, only where both rows carry a value):

| Class | Rule | Effect |
|---|---|---|
| `blocked` | any difference in strength set, formulation, measurement unit, or pack size | **approval refused server-side (409)** with the exact reasons |
| `review` | strength, formulation or unit missing on ≥1 row | approval allowed only with an explicit `acknowledge_missing` (server 422 otherwise) — missing data is never proof of equivalence |
| `high` | all identity evidence present and equal | approval allowed directly |

All comparisons are exact string/set equality on deterministic token
extractions — no probabilistic scoring, no AI. Confidence is one of
`high / review / blocked` and is shown on every candidate card together with
the matched evidence and the full difference list.

## 4. Review interface and actions

The existing “Duplicate medicine / consumable review” card in the CGHS bill
review flow is now live. Each candidate group shows: original row details
(name, service code/HSN/PMIS, strength/form/unit/pack, department, payer
category, qty, rate, amount, source page + SL), the reason for the
suggestion (matched-on basis), matching evidence and confidence, and every
difference (including rate differences and distinct-PMIS notes).

Actions: **Approve merge · Reject suggestion · Keep separate for later ·
Undo merge** (plus an explicit two-step “acknowledge & approve” for
review-confidence groups). Nothing merges automatically; the *Analyze*
button only computes candidates and stores nothing (verified stateless by
`test_analyze_is_stateless_and_deterministic`). Decisions become recordable
once the draft is saved; the hint text says so. The draft-review screen’s
discrepancy panel also shows pending/active/undone duplicate counts.

## 5. Merge, undo and audit semantics

`POST /api/claims/cghs/<id>/duplicates` records actions server-side inside
the encrypted claim (Phase 2.1 storage):

- **Approve** creates a *separate* `merged` object linked to every source
  row: exact Decimal qty sum, paise-exact amount sum, every original rate and
  per-row amount retained in `rates[]`, `rate_difference: true` when rates
  differ, department/payer group carried from the sources (items never move),
  `approved_at/approved_by` stamped server-side. The extraction snapshot is
  untouched — verified byte-identical after merging — so nothing can
  double-count (merged total always equals the sum of source amounts).
- **Undo** sets `status="undone"`: the decision and merged audit record stay
  (history `approve → undo`), originals are exactly as before, and a second
  undo is refused (409). Re-merging requires a new explicit approval, which
  appends to the history (`approve → undo → approve`) — an undone merge is
  never silently re-applied, including across save/reopen
  (`validate_decisions` re-checks every approved+active merge against the
  deterministic rules at save time and fails the save loudly on violation).
- **Reject / Keep separate** are recorded with notes; they cannot silently
  replace an active merge (409 — undo first).
- Every event carries `{action, at, by, note}` history; decisions,
  history and merged audit survive save/reopen and re-save roundtrips.

## 6. Duplicate candidate statistics (five actual bills, neutral labels)

Labels BILL_1..BILL_5 are fixed-order neutral labels; no filenames or
patient information appear in distributable files.

| Label | Items | In scope | Out of scope | Groups | Rows in groups | High | Review | Blocked | Composites |
|---|---|---|---|---|---|---|---|---|---|
| BILL_1 | 1,149 | 730 | 419 | 96 | 642 | 0 | 92 | 4 | 4 |
| BILL_2 | 1,419 | 936 | 483 | 119 | 847 | 0 | 111 | 8 | 0 |
| BILL_3 | 984 | 603 | 381 | 87 | 531 | 0 | 81 | 6 | 3 |
| BILL_4 | 1,395 | 775 | 620 | 100 | 661 | 0 | 96 | 4 | 0 |
| BILL_5 | 2,451 | 1,489 | 962 | 143 | 1,351 | 0 | 137 | 6 | 2 |
| **Total** | **7,398** | **4,533** | **2,865** | **545** | **4,032** | **0** | **517** | **28** | **9** |

`groups_high` is 0 on the real bills because the source PDFs almost never
print a measurement unit in the item rows — every real group is therefore
`review` confidence (missing evidence raises the review requirement, exactly
as specified). The `high` path is exercised by the synthetic suite. These
statistics are pinned as exact assertions in
`tests/private/test_duplicates_private.py`.

## 7. Correctly rejected false-positive matches (real data)

All of the following were *identified as candidates* (same base name) and
then **blocked — never mergeable** — by the safeguards:

| Example | Bill | Why rejected |
|---|---|---|
| `LOX` gel vs `LOX` injection | BILL_1/2/3/4/5 | different formulation **and** strength (`2%+30G` vs `2%`) |
| `STORVAS` 40MG vs 80MG | BILL_1 | different strength |
| `ADDBACTAM` 1G vs 2G | BILL_2 | different strength |
| `ATORVA` 40MG/10s vs 20MG/15s | BILL_2 | different strength **and** pack size |
| `AZEE` injection vs tablet | BILL_4 | different formulation |
| `DYTOR` 5MG tablet vs 2ML injection | BILL_4 | different strength and formulation |
| 68 × `IP CONSULTATION CHARGES`, 49 × `NEBULIZER THERAPY`, room-rent repeats | BILL_1 | service rows out of duplicate scope — no candidate at all |
| `SYNTHETIC PARACETAMOL 500MG TABLET` vs `… TABLET PLUS` | synthetic | similar names never group (no fuzzy matching) |

Conversely, genuinely-identical rows **with different PMIS references**
(e.g. the real enema rows with 2–3 distinct PMIS values, and groups with up
to 49 distinct PMIS references) are correctly identified as candidates —
PMIS differences never block and never split a group.

## 8. Tests — exact counts and results

Workspace run, 2026-12-11:

```
Full suite:  126 passed / 0 failed / 0 skipped  (42.59 s)
  distributable tests/          97 passed
    test_duplicates.py         19   (new, Phase 4 — synthetic scenarios)
    test_portal_workflow.py    17   (Phase 3)
    test_security.py           11
    test_catalogue.py           9
    test_money.py               7
    test_navigation.py          7
    test_preservation.py        6
    test_screen_separation.py   6
    test_startup.py             4
    test_models.py              4
    test_finance_mapping.py     4
    test_extract_api.py         3
  tests/private/               29 passed (workspace-only; never distributed)
    test_duplicates_private.py  7   (new, Phase 4 — actual five bills)
    test_extraction_private.py 14
    test_finance_values_private 4
    test_preservation_private   3
    test_extract_api_private    1
```

The 13 mandated scenarios map to: exact detection (1), different-PMIS
candidates (2), strength block (3), formulation block (4), unit block (5),
payer-group separation (6), similar-names rejection (7), rate preservation
(8), exact aggregation (9), no double-counting (10), undo (11),
save/reopen (12), composite decomposition (13) — plus blocked-approve 409,
missing-evidence 422/acknowledgement, reject/keep-separate recording,
forged-merge save refusal, stateless/deterministic analysis, and endpoint
validation. Private tests pin the per-bill statistics of §6 and prove
merge/undo/reopen on a real bill (evidence: `test_real_merge_undo_reopen_evidence`
— approve → reopen active → undo → reopen undone → re-save stays undone,
extraction byte-identical throughout).

Verification honesty: no browser automation was run (constraint); all four
inline scripts passed `node --check`, and every decision path is covered by
the HTTP-level tests above. No claim of manual browser verification is made.

## 9. Known limitations

1. Measurement units are almost never printed on the source bills, so real
   groups carry `review` confidence and require the explicit acknowledgement
   step — by design, not a defect.
2. Generic/active-ingredient evidence does not appear in these bills’ alias
   cells (they contain tariff codes); the matcher accepts a generic field as
   evidence when present but cannot derive one — documented, not invented.
3. Pack-size detection is a deterministic regex (`10's`, `10S`, `10 PCS`…)
   over the item name; unusual pack spellings may be missed (missing data
   raises review, never equivalence).
4. Fuzzy/alias-based cross-name matching is intentionally absent — the
   matcher is conservative and may miss brand-spelling variants; it will
   never propose a similar-name merge.
5. Candidate groups require ≥2 in-scope rows in one department and payer
   group; cross-department duplicates are surfaced only within their own
   department (merging across departments is prohibited).

## 10. Deliverables

- Updated source: `app/duplicates.py` (new), `app/models.py`,
  `app/server.py`, `app/static/index.html`, `tests/test_duplicates.py`,
  `tests/private/test_duplicates_private.py`.
- This report: `PHASE_4_REPORT.md` (sanitised — neutral bill labels, no
  patient identifiers, no private-audit content).
- Backup: `GovClaim-Studio-Release-Phase4.zip` +
  `GovClaim-Studio-Release-Phase4.zip.sha256` — distributable source,
  distributable tests, manifests, public catalogue inputs and Phase 1–4
  reports. Excluded by rule: the five patient bill PDFs,
  `PROJECT_INPUT_AUDIT.md`, `tests/private/`, `data/claims/`, `.git`,
  virtualenvs and previous release archives.

Phase 4 is reported complete here. **Phase 5 has not been started** —
waiting for review.
