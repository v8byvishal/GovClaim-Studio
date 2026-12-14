# PHASE 3 REPORT — CGHS Portal Paste and Claim Draft Integration

Branch: `arena/188bdcde-govclaim-studio` · Date: 2026-12-11
Predecessors: `PHASE_1_REPORT.md`, `PHASE_2_REPORT.md`, `PHASE_2_1_CORRECTION_REPORT.md`
(see the Phase 2.1 report for the Git-history disclosure about pre-existing files;
it is not repeated in full here).

---

## 1. Scope and constraints honoured

Phase 3 implements **CGHS Portal Paste and Claim Draft Integration** only.

Done:

- reliable raw-text capture of the portal paste (byte-exact) + a parser
  interface with evidence;
- validate/preview of the parse, correction of uncertain/incorrect fields;
- one saved CGHS claim draft combining hospital-PDF extraction + portal paste
  + correction history, with source-conflict flagging;
- a draft review screen separating patient & admission, hospital bill
  financial summary, CGHS portal claim information, department items and
  unresolved discrepancies;
- save/reopen preserving complete information, original evidence and
  correction history, using the Phase 2.1 encrypted storage (AES-256-GCM).

Deliberately NOT done (per constraints): Fresh Empanelment / ±5% rules,
rate-column selection, duplicate merging, final PDF generation, any Railway
workflow change, any CGHS→Railway data flow, OCR, app restart/recreation,
Phase 4 work.

## 2. Inspection of portal-paste inputs (done first)

1. **No real CGHS portal sample exists** anywhere in the workspace (Phase 0
   blocker: `PROJECT_INPUT_AUDIT.md` §8 — that file stays private/untracked).
   Therefore **no CGHS portal field formats or parsing rules were invented**.
2. The existing portal copy/paste enhancement workflow already in the UI was
   preserved: a JavaScript heuristic (`parsePortalText`) that detects a
   description+amount header row and splits tab / 2+-space cells.
   It was **ported to the server as-is** (`app/portal.py`) so the preview the
   user sees is produced by the same code path that persists the claim.
   The heuristic's behaviour was not extended or "improved" — it cannot be
   validated without a real sample.
3. Defect found in the old UI path: `saveDraft` trimmed the pasted text
   (`.trim()`), so the stored copy was not byte-exact. Fixed: the payload now
   sends `String(portal.value)` verbatim; the server stores it unmodified.
4. Defect found: there was no way to reopen a saved claim. Added (CGHS only).
5. Railway `rw*` UI and the Railway save path were left unchanged apart from
   now also receiving the raw (untrimmed) paste — its parsing/workflow is
   untouched.

## 3. Backend

### 3.1 `app/portal.py` (new)

- `parse_portal(raw)` → structure carried by `PortalClaimPaste`:
  - `rows`: code/description/qty/rate/amount with **`line` (source
    location), `source_text` (exact line), `confidence="low"`,
    `review=True`, note** — every row is an unvalidated heuristic candidate;
  - `lines`: every input line with `n`, byte `offset`, `raw_segment`
    (exact slice of the raw text), classification
    (`blank|header|row|unrecognized`), `row_index`;
  - `unrecognized`: lines the heuristic did not consume, retained **verbatim
    with line number — never discarded**;
  - `row_total` (Decimal → paise-exact money string), `parse_status`
    (`not_parsed|parsed|no_rows`), `fields=[]`,
    `mapping_status="awaiting_sample"`.
- `apply_portal_corrections(parsed, corrections)`: user corrections are
  stored **separately** with `original` (first-seen parsed value), `value`,
  `applied` flag and a note when the target no longer exists. **Original rows
  and the original `row_total` are never mutated.** The corrected view is
  computed on demand via `effective_rows` / `effective_total`.
- `detect_conflicts(claim)`: compares the effective portal row total against
  the hospital bill service amount (`claim.finance`, falling back to the
  extraction snapshot). On mismatch it returns ONE conflict object keeping
  **both values with both sources labelled** (`portal_source`,
  `hospital_source`), status `open`. A top-level correction whose field is
  `source_conflict:<key>` marks it `reviewed` and keeps the resolution —
  the original values remain present. Nothing is ever merged into a single
  value, and no portal field is duplicated into the hospital side (or vice
  versa): the conflict entry is a comparison record, not a field copy.
- `FIELD_MAPPINGS = {}` and `SCALAR_CONFLICT_PAIRS = []` with
  `mapping_status="awaiting_sample"` — scalar mappings and field-level
  conflict pairs stay empty until a real portal sample supplies them.

### 3.2 Models (`app/models.py`)

- `PortalClaimPaste` gained `lines`, `fields`, `unrecognized`, `corrections`,
  `row_total`, `mapping_status` (raw text was already there, documented as
  verbatim).
- `ClaimDocument` gained `source_conflicts` (list of conflict records).

### 3.3 Server (`app/server.py`)

- `build_claim`: parses `portal_raw` (string-typed, never trimmed),
  applies `portal_corrections`, attaches `source_conflicts` from
  `detect_conflicts`.
- `POST /api/claims` response now includes `source_conflicts`.
- New `POST /api/portal/parse` `{text, portal_corrections?}` (≤ 1 MB,
  explicit 413 when larger) → the evidenced parse for preview; scalar
  mappings reported as awaiting a sample.
- Save/load continue through the Phase 2.1 `ClaimStore` (AES-256-GCM
  envelope, scheme-separated directories).

## 4. UI (`app/static/index.html`)

CGHS portal card (Railway untouched):

- **Parse** button now calls the server parser for CGHS (Railway keeps its
  existing in-browser heuristic), so preview = persisted representation.
- Preview table gained an **Evidence** column (`L<n>`, full source line in
  the tooltip); rows with review flags are highlighted.
- **`#portalUnrecognized`** panel lists every unrecognized line verbatim
  with its line number (capped display, count always shown).
- **Corrections** section: pick a row field, enter the corrected value,
  record it. Each correction shows `original → value` (and `not applied`
  when the target is missing). Re-parsing reapplies corrections server-side
  and reports `applied`/`original` without touching originals.
- Row total shown is the corrected (effective) total, computed client-side
  from the stored corrections.

Draft review screen (new card before Bill summary), five panels:

1. **Patient & admission** — name/UHID/IP/age-sex/dates with source tag;
2. **Hospital bill financial summary** — service amount, totals,
   authorization, deposit/to-pay/net with source tag;
3. **CGHS portal claim information** — raw-text size (verbatim), parsed row
   count, row total, unrecognized count, corrections count, mapping status;
4. **Department-wise bill items** — department/item counts + source filename;
5. **Unresolved discrepancies & review items** — extraction warnings,
   open source conflicts (with a *Record review* control), portal review
   flags, correction history (form + portal corrections listed separately).

Save flow: exact paste + portal corrections + merged form corrections
(de-duplicated against loaded-draft history) → response conflicts refresh
the review screen. Reopen flow: CGHS saved rows gain an **Open** button →
`GET /api/claims/cghs/<id>` → navigation to CGHS → extraction re-applied
through the normal pipeline → saved claim values overlaid → raw text placed
byte-exact into the textarea → stored parse structure reused (no re-parse)
→ correction history and conflicts restored.

## 5. Field mappings that need a real portal sample (documented gaps)

Nothing below is implemented or guessed — each item requires an actual CGHS
portal paste/export to define:

| # | Mapping / rule | Why a sample is required |
|---|----------------|--------------------------|
| 1 | Scalar fields: patient name, UHID/IP, claim/enhancement number, sanction number, dates, payer/office identifiers | label spellings, order, separators unknown |
| 2 | Claim-body totals (gross, deductible, net claim) and where they print | layout unknown; would also widen conflict pairs (`SCALAR_CONFLICT_PAIRS`) |
| 3 | Column semantics beyond the existing heuristic (code vs SL no., rate vs tariff, GST/tax columns) | current header regex is inherited, unvalidated |
| 4 | Row validity rules (which rows are data vs subtotals/footers) | prevents subtotal rows being parsed as items |
| 5 | Currency/number formats actually used (₹ placement, lakh grouping, decimals) | parser accepts `1,234.56`-style only |
| 6 | Multi-page/multi-table pastes (table restarts, repeated headers) | single-table assumption inherited from the JS heuristic |
| 7 | Rate-column selection (non-NABH / NABH / super-speciality) for portal rows | explicitly blocked until confirmed by the user |
| 8 | Duplicate/near-duplicate row presentation in the portal body | duplicate-merging is prohibited; presentation rules unknown |

## 6. Tests

New file: `tests/test_portal_workflow.py` — **17 focused tests** (no browser
suites). All portal texts are clearly labelled **SYNTHETIC fixtures exercising
the parser interface** — they are not and do not claim to be real portal
exports; extraction payloads use the same synthetic shape as the Phase 2
distributable tests.

Coverage: byte-exact raw roundtrip (CRLF/leading whitespace/tabs);
row evidence (line + source text); unrecognized retention through
save+reload; conflict detection/labels/no-conflict/review-preserved;
correction originals untouched + effective view; invalid correction target
kept; combined draft save+reload (extraction + portal + corrections +
conflicts + warnings); encrypted envelope (no plaintext beside ciphertext);
CGHS/Railway isolation; parser honesty (`fields==[]`,
`mapping_status=awaiting_sample`, honest `parse_status`); 1 MB/413 and
type-validation of the parse endpoint.

**Exact results** (workspace run, 2026-12-11):

```
Full suite:  100 passed / 0 failed / 0 skipped  (36.22 s)
  distributable tests/          78 passed
    test_portal_workflow.py    17   (new, Phase 3)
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
  tests/private/               22 passed (run only in the private workspace;
                                       never distributed)
```

Private suite (run in the private workspace where the source PDFs exist):
**22 passed / 0 failed** — Phase 3 did not touch extraction logic.

Verification honesty: the browser was **not** automated (no browser suites by
constraint). All four inline scripts were syntax-checked with `node --check`;
server-side flows are covered by the tests above. No claim of manual browser
verification is made.

## 7. Known portal-parsing limitations

1. **No real sample** — every parsed row is heuristic, `confidence=low`,
   `review=True`; scalar fields are not mapped at all.
2. The row heuristic inherits the original JS behaviour: single table,
   tab or 2+-space cells, description+amount header detection; subtotal or
   footer rows inside the table can be misread as items (mitigated by
   evidence + review flags + corrections, not by guessing).
3. Only `code/description/qty/rate/amount` are extracted per row; other
   portal columns are retained only inside `source_text`/`raw_segment`
   (never discarded, not structured).
4. Conflict detection has exactly one active pair (portal row total vs
   hospital service amount) plus the empty registry for future pairs.
5. Corrections target parsed rows only (`rows[i].<field>`); scalar-field
   corrections await mappings (§5).
6. Unrecognized-line display caps at 20 lines in the UI (full list is in
   the saved data); counts always reflect the full set.

## 8. Deliverables

- Updated source: `app/portal.py` (new), `app/models.py`, `app/server.py`,
  `app/static/index.html`, `tests/test_portal_workflow.py`.
- This report: `PHASE_3_REPORT.md` (sanitised — no patient identifiers, no
  private-audit content, no private-test internals).
- Backup: `GovClaim-Studio-Release-Phase3.zip` + `GovClaim-Studio-Release-Phase3.zip.sha256`
  — distributable source, distributable tests, manifests, public catalogue
  inputs and Phase 1/2/2.1/3 reports. Excluded by rule: the five patient
  bill PDFs, `PROJECT_INPUT_AUDIT.md`, `tests/private/`, `data/claims/`
  (encrypted drafts), `.git`, virtualenvs and previous release archives.
  (Patient material remains excluded per the Phase 2.1 decision; see that
  report for the Git-history disclosure.)

Phase 3 is reported complete here. **Phase 4 has not been started.**
