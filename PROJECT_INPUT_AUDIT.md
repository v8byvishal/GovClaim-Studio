# GovClaim Studio — Project Input Audit (Phase 0)

Date: 2026-12-11 · Branch: `arena/333b7b31-govclaim-studio`
Scope: inspect and document the uploaded inputs only. No application code, no HTML changes, no release ZIP in this phase.

---

## 1. Uploaded file inventory

| # | File | Size | Extent | Role |
|---|------|------|--------|------|
| 1 | `GovClaim_Studio_Dual_Scheme_UI_Starter.html` | 62 KB | 457 lines, single file (CSS + HTML + JS) | UI design & workflow reference |
| 2 | `35394.pdf` | 206 KB | 78 pages | Hospital bill sample |
| 3 | `39538(1).pdf` | 239 KB | 95 pages | Hospital bill sample |
| 4 | `43252.pdf` | 189 KB | 68 pages | Hospital bill sample |
| 5 | `43514.pdf` | 230 KB | 95 pages | Hospital bill sample |
| 6 | `44061.pdf` | 351 KB | 160 pages | Hospital bill sample |
| 7 | `New CGHS rates applicable to empanelled.pdf` | 1.86 MB | 103 pages | CGHS Semi-Private rate catalogue |
| 8 | `README.md` | 17 bytes | stub (`# GovClaim-Studio`) | none |
| — | Railway rate catalogue | **not uploaded** | — | see §8 |

Quick identity of the five bills (all one hospital/template — see §3):

| File | Patient | IP No. | Bill No. | Stay | Ward | Depts | Printed Service Amount |
|------|---------|--------|----------|------|------|-------|------------------------|
| 35394 | Mr. H K TORIYA | BPLIP35394 | BPL-ICR-25689 | 30-May-2026 → 26-Jun-2026 | MICU | 12 | 1,551,853.00 |
| 39538(1) | Mr. KAMTA PRASAD TIWARI | BPLIP39538 | BPL-ICR-29191 | 10-Aug-2026 → 08-Sep-2026 | MICU | 13 | 1,279,654.00 |
| 43252 | Mr. MICHEAL TOPPO | BPLIP43252 | BPL-ICR-31830 | 06-Oct-2026 → 29-Oct-2026 | 5th Floor Semi Private rooms | 14 | 1,488,205.00 |
| 43514 | Mr. ONKAR PRASAD DUBE | BPLIP43514 | BPL-ICR-32447 | 10-Oct-2026 → 13-Nov-2026 | MICU | 14 | 1,094,827.00 |
| 44061 | Mr. SANTOSH KUMAR SHARMA | BPLIP44061 | BPL-ICR-33538 | 18-Oct-2026 → 05-Dec-2026 | Stroke ICU | 15 | 3,349,069.00 |

All five: payer `TPA/Corporate(1) = CENTRAL GOVERNMENT HEALTH SCHEME(CGHS)`, employer `APOLLO BHOPAL GENERAL`, GSTIN `23ADEFS5580L1ZQ`, document type `In Patient Bill - Bill of Supply` (Tax Invoice = 0.00, reverse charge), footer `APOLLO SAGE HOSPITAL`.

---

## 2. HTML screen and workflow inventory

### 2.1 Screens (sidebar navigation)

| Screen | Element | State |
|--------|---------|-------|
| CGHS Billing | `#page-cghs` | main CGHS workflow |
| Railway Billing | `#page-railway` | mirror of CGHS with `rw*` ids |
| Saved Bills | `#page-saved` | placeholder ("0 records", no storage) |
| Settings | `#page-settings` | Hospital profile (name, address, empanelment reference) + PDF print settings (A4 / Portrait / renderer "Pending") |
| Preview modal | `#previewModal` | layout preview of the final claim (works from typed values only) |
| Toast | `#toast` | stub feedback |

Top bar: breadcrumb + "Backend integration pending" chip. Sidebar footer: "UI starter loaded — backend services not connected yet."

### 2.2 CGHS workflow (4 steps shown in the workflow bar)

`01 Hospital bill → 02 Portal data → 03 Department review → 04 Final PDF`, implemented as these cards:

1. **Hospital bill PDF** — drag/drop + file select (`#hospitalPdf`), file meta row, then **Patient & bill details** (12 fields): Patient name, Age, Sex, UHID, IP number, Hospital bill number, Bill date, DOA, DOD, Doctor, Speciality, Ward/bed. Tagged "Source-linked fields" — intended to be auto-filled from the PDF, every value editable.
2. **CGHS portal data paste** — textarea (`#portalPaste`) + Clear / Parse preview. Parser (`parsePortalText`) is a generic whitespace/tab-split heuristic with header detection; shows a preview table (Code, Description, Qty, Rate, Amount), row count, and a summed "Portal claim total". Feedback text explicitly says the scheme-specific parser mapping must be reviewed before production use. Original pasted text is to be retained with the claim.
3. **Semi-Private rate list** — file upload (`.pdf,.xlsx,.xls,.csv,.xlsm`); currently records file name only ("Import backend pending"). **Ward category** selector: General / Semi-Private (default) / Private, with notes `× 1.10`, `× 1.00`, `× 1.15` — "applies to procedures only… No adjustment to medicines or consumables." Only the note text changes; no calculation exists yet.
4. **Financial summary & payment details** (14 fields): Service amount, Total discount, Amount after discount, Bill of Supply, Tax Invoice, Total payable, Authorization amount, Deposit Cash, Deposit NonCash, To Pay Cash, To Pay NonCash, To be refunded, Net payable, Amount in words. Tagged "Footer extraction".
5. **Pharmacy & consumables (Hospital bill annexures)** — 6 department tabs: IP Pharmacy, OP Pharmacy, OT Pharmacy, Cathlab Consumables, OT Consumables, Ward Consumables. Table columns: Item ID/Code · Item description · HSN · PMIS/Reference · Qty · Unit rate · Amount · Source. Currently every tab click replaces the table with a "backend not connected" placeholder.
6. **Duplicate medicine / consumable review** — description only (identity comparison: item code, name, ingredient, strength, form, pack, unit; safe-merge controls: side-by-side preview, approve/reject, undo, separate payer categories, original-row history). Empty state: candidates appear after extraction backend is connected.
7. **Bill summary & reconciliation** — 4 metrics: Hospital bill total (from PDF), Portal claim total (from paste), Payer payable, Patient payable. Review bar states backend integration pending.
8. **Bottom actions** — Preview layout (works), Save draft (toast stub), **Generate final PDF (disabled** — "Connect the final PDF backend first").

### 2.3 Railway screen

Structurally identical to CGHS with `rw*` ids and two differences: the paste card is labelled "Railway claim data paste" and marked **Optional**, and copy refers to a Railway portal/approved claim source. Same 6 department tabs, same 14 finance fields, same ward selector and rate-list upload (each scheme keeps its own rate-list import), same disabled Generate button.

### 2.4 Incomplete / placeholder interactions (to be wired in later phases)

- PDF select: stores file name/size only — no extraction.
- Rate list upload: file name only — no import, no validation.
- Ward selector: toggles note text only — no multiplier applied anywhere.
- Portal parse: generic heuristic shared by both schemes; not scheme-specific; no persistence of raw text.
- Department tabs: replace the table with a placeholder message; no data model behind them.
- Duplicate review: static empty state.
- Save draft / Save claim / New claim: toasts and form-clearing only; no storage (`savedCount` never changes).
- Settings inputs: not wired (no ids, no persistence).
- Generate final PDF: permanently disabled.
- **UI defect:** both `#page-cghs` and `#page-railway` carry class `page active` at load, so both sections render stacked until a nav button is clicked.
- Visual direction to preserve: aubergine/gold palette, sidebar + sticky topbar, card-based layout, 4-step workflow bar, department pill tabs, sticky bottom action bar, preview modal, toast, responsive breakpoints.

---

## 3. Hospital bill field and department mapping

### 3.1 Document anatomy (identical template in all 5 bills)

| Page block | Content |
|------------|---------|
| Page 1 (header) | Patient/payer header fields + department summary table `SL. No · Service (dept name + `(999311)`) · Amount(₹)` |
| Page 2 (financial summary) | Label/value pairs + amount in words + signatures (patient/attendant, generated by, cashier/manager) |
| Middle pages | Department detail sections, in order, each with running header `Name / IP No / Bill No` |
| Near end | `Bed Details` table + `Payer Payable Total` |
| End | `Patient Payable` section (own line items, own dept totals) + `Patient Payable Total` + `Grand Total` + legends |
| Last page | `Profile Breakup` (package contents, no amounts) + `Disclaimer` |

### 3.2 Header fields (page 1) → UI patient fields

| Bill field | UI field | Notes |
|------------|----------|-------|
| Name | Patient name | prefixed "Mr." |
| Age | Age | printed as `83Yr 6Mth 21Days` — needs parsing or raw retention |
| Sex | Sex | Male in all samples |
| UHID | UHID | e.g. `ASHB.0000109897` — **double-struck text** (printed twice with offset) |
| IP Number | IP number | e.g. `BPLIP35394` — also double-struck |
| Bill No | Hospital bill number | e.g. `BPL-ICR-25689` |
| Bill Date + Time | Bill date | two text runs overlap at the same position; must be reconstructed positionally |
| Admission Date | DOA | with time |
| Discharge Date | DOD | with time |
| Doctor Name | Doctor | |
| Speciality | Speciality | |
| Ward Name + Bed No | Ward / bed | two separate bill fields |
| *(no UI field)* | — | Father/Guardian/Spouse Name (varies, see §5), Address + Cell No, PAN, Bill To(1), Reference No, GSTIN, Billing Type, Authorization No, TPA/Corporate, Employer Name — retain as extracted evidence even though the starter UI has no slot |

### 3.3 Financial summary (page 2) → UI finance fields

Direct 1:1 mapping: Service Amount → Service amount; Total Discount; Service Amount After Discount (Bill of Supply) → Amount after discount; Bill of Supply; Tax Invoice; Total Payable Amount → Total payable; Authorization Amount(1) (+ payer name) → Authorization amount; Deposit (Cash:x, NonCash:y) → Deposit Cash / NonCash; To Pay (Cash:x, NonCash:y) → To Pay Cash / NonCash; `Refunded () 0.00` **or** `To be Refunded 38.00` → To be refunded (two label variants across bills); Net Payable; Amount in words.

### 3.4 Department detail line items (payer section)

Column layout (verified by word-position extraction; first page of each department only — continuation pages have no column header):

`SL. No | Service Code | Service Name (Order No.) | Alias Code | Dr Name | Start Date | End Date | Qty/Duration (in mins) | Reference Tariff | Dis (%) | Amount(₹)` under a super-header **"Payer Payable"**.

- **Service Name cell** embeds: HSN (`( HSN:30049099 )`), PMIS (`(PMIS404799082 )` — one observed variant `PMIN…`), order/blood-bank IDs (`(IBR000083353 )`, `(234911 )`). These must be parsed out to feed the UI's HSN and PMIS/Reference columns.
- **Alias Code cell** = three stacked lines: payer alias (`CGHS-C / CGHS-L / CGHS-B / CGHS-G / CGHS-N / CGHS-P / CGHS-R`, sometimes kerned as `C GHS-B`), a tariff code wrapped after 7 characters (`N002-20` + `25` → `N002-2025`), i.e. codes like `N002-2025`, `B111-2025`, `LB088-2025`, `C008-2025`, `T004-2025`. One observed row renders inconsistently (`CGHS-` / `LB088-2` / `025`).
- **Qty/Duration**: numeric pieces (`1.00`, `0.25`, `4.00`) or duration strings (`1051hr`, `47min` stacked).
- **Amount** = Qty × Reference Tariff × (1 + Dis/100); Dis is 0 or negative (e.g. −75, −50) in samples. Verified exactly on multiple rows.
- **Sub-group headers** inside a department (three kinds): service-type (`Blood Bank`, `Cath Lab`, `Consultation`, `Emergency Medical Services`, `Wards Others`, `Physiotherapy and Rehab Center`), product group (`Blood Bank - 1 Products`), and date group (daily sections for Equipment / Room Rent, e.g. `24-Oct-2026`), each ending with `Dept Sub Total :`.
- Department section header line: `Dept Name(999311 )`; ends with `Dept Total :`. `999311` is constant across all departments and bills.

**Patient Payable section** (own table): `SL. No | Service code | Service Name | Dr Name | Start Date | End Date | Qty/Duration | Ref tariff | Dis (%) | Amount(₹)` — **no Alias Code column**. It repeats department headers, so extraction must distinguish payer vs patient sections to avoid double counting.

### 3.5 Departments present per bill

| Department | 35394 | 39538 | 43252 | 43514 | 44061 |
|---|---|---|---|---|---|
| Blood Bank Procedure | ✓ | ✓ | ✓ | — | ✓ |
| Cathlab Consumables | ✓ | — | — | — | — |
| Consultation | ✓ | ✓ | ✓ | ✓ | ✓ |
| Equipment | ✓ | ✓ | ✓ | ✓ | ✓ |
| Hospital services (others) | — | ✓ | ✓ | ✓ | ✓ |
| Investigations | ✓ | ✓ | ✓ | ✓ | ✓ |
| IP Pharmacy | ✓ | ✓ | ✓ | ✓ | ✓ |
| Medical Services | — | — | — | ✓ | — |
| Non Invasive Procedure | ✓ | ✓ | ✓ | ✓ | ✓ |
| OT Consumables | ✓ | ✓ | ✓ | ✓ | ✓ |
| OT Pharmacy | ✓ | ✓ | ✓ | ✓ | ✓ |
| Outsource Investigations | — | — | ✓ | — | ✓ |
| Package Charges | — | — | — | ✓ | ✓ |
| Physiotherapy | ✓ | ✓ | ✓ | ✓ | ✓ |
| Profile | ✓ | ✓ | ✓ | ✓ | ✓ |
| Room Rent | ✓ | ✓ | ✓ | ✓ | ✓ |
| Ward Consumables | — | ✓ | ✓ | ✓ | ✓ |

- **Patient Payable section depts:** IP Pharmacy in all five; 44061 additionally has Investigations and Outsource Investigations.
- UI annexure tabs cover only 6 of these; **OP Pharmacy never occurs in any sample**; Cathlab Consumables only in 35394. The other departments (Consultation, Investigations, Room Rent, Equipment, …) belong to the main claim body, not the pharmacy/consumables annexures.

### 3.6 Reconciliation verification (performed in this audit)

| Check | 35394 | 39538 | 43252 | 43514 | 44061 |
|---|---|---|---|---|---|
| Σ page-1 dept rows = Σ `Dept Total` = Σ `Dept Sub Total` (exact, paise) | ✓ 1,551,852.53 | ✓ 1,279,653.59 | ✓ 1,488,205.23 | ✓ 1,094,826.77 | ✓ 3,349,068.56 |
| Printed Service Amount (p2) vs exact sum | 1,551,853.00 (= round) | 1,279,654.00 (= round) | 1,488,205.00 (= round) | 1,094,827.00 (= round) | 3,349,069.00 (= round) |
| Payer Payable Total + Patient Payable Total = Grand Total | ✓ | ✓ | ✓ | ✓ | ✓ (but see §5) |
| Spot line-item sums vs printed dept totals | Blood Bank 7×3,150 + 5×1,550 = 29,800 ✓; Room Rent 27 rows = 114,600.00 ✓; OT Pharmacy 25 rows = 6,704.84 ✓ | — | — | — | — |
| Cross-check page-1 dept = payer dept total + patient dept total | IP Pharmacy 1,128,409.20 + 23,830.11 = 1,152,239.31 ✓ | — | — | — | Investigations 203,310 + 27,600 = 230,910 ✓; Outsource Inv. 48,348 + 20,752 = 69,100 ✓ |

Conclusion: department subtotals reconcile with printed totals in all five bills, with the printed Service Amount rounded to whole rupees. Full line-level verification is a Phase 2 test task.

---

## 4. CGHS and Railway rate catalogue structure

### 4.1 CGHS catalogue — `New CGHS rates applicable to empanelled.pdf`

- Document: `5-16/CGHS(HQ)/HEC/2024(PartI) I/3807087/2025`, section **"B) Rate list for Semiprivate ward for HCOs in Y (Tier II) cities"**; printed pages 109–211. Bhopal is in the indicative Y (Tier II) city list — matches the sample hospital's city.
- Pages 1–3: front matter (guidelines, ward-entitlement method, multiple-surgery rules 100/50/25 %, bilateral 50 %, within-package-period 75 %, package duration caps 12/7/3/1 days).
- Pages 4–103: single table type, header `CGHS rates for Tier II (Y City) / Rates for Semi-Private`:

| Column | Content |
|--------|---------|
| Sr. No | 1–1998, continuous, no gaps |
| CGHS Code | unique, e.g. `CN001`, `LB007`, `OR001`, `NS002`, `NU001`, `HC001` (39 prefixes: CN, LB, RI, PI, PP, NM, BY, RP, CA, CT, RT, IT, PT, BT, DI, DP, OI, OP, EI, EP, CC, BC, GP, HN, SK, CI, CP, CV, GS, GI, MG, AG, PS, OG, NU, NI, NS, OR, BP, HC) |
| CGHS TREATMENT PROCEDURE/INVESTIGATION LIST | free-text description |
| Rates for Semi-Private Ward — **three sub-columns: Non-NABH / NABH / Super Speciality** | integer ₹ |
| Speciality Classification | e.g. Consultation, Laboratory Investigation, Orthopaedics Procedure, Critical Care |

- **Record count: 1998. Duplicates: none** (no repeated CGHS code, no code shared by two descriptions, case-insensitive check also clean). **Missing/blank cells: none** (code, description, all three rates, classification all populated; no non-numeric rates). Rate range 31 – 1,350,000 (Non-NABH column).
- Non-NABH < NABH in 1978/1998 rows; NABH = Super Speciality in 1516 rows — the three columns are alternative accreditation rates for the same record, **not** conflicting records; the base column must be chosen explicitly (§8).
- Speciality Classification has two case-variant labels (`Behavioural Therapy`/`Behavioural therapy`, `ENT Investigation`/`ENT investigation`) — normalization only, no rate impact.
- The catalogue contains **no pharmacy/medicine tariff lines** and no separate room-rent tariff (ICU/CCU appears only as package `CC001`, "For all categories of ward entitlement"). This supports the rule that ward multipliers never touch medicines/consumables.
- **Front-matter conflict:** guideline (a) states general ward = −5 % and private ward = +5 % of the semi-private rate, and guideline (b) keeps radiotherapy/investigations/day-care uniform regardless of ward. The product specification mandates ×1.10 / ×1.00 / ×1.15. Recorded here as an ambiguity (§5); implementation follows the product specification.

### 4.2 Railway catalogue

**Not provided.** No Railway rate file exists in the workspace. CGHS and Railway catalogues must remain fully separate; no Railway rates may be derived from the CGHS list (§8).

---

## 5. Data-quality issues and ambiguities

**Bills**

1. Printed Service Amount / Grand Total are rounded to whole rupees while department figures carry paise (exact-sum differences of ₹0.23–₹0.47 in all five bills). Money must be handled in integer paise; printed-rounding must be modelled, not assumed equal.
2. **44061 internal inconsistency:** `Payer Payable Total = 3,250,902.00` vs page-2 Authorization/Net Payable `3,250,901.00`; `Patient Payable Total = 98,167.00` vs page-2 To Pay `98,168.00`. Each pair is ₹1 apart; both pairs still sum to Grand Total 3,349,069.00. Flag for human review; do not silently pick one.
3. **35394 and 39538:** Deposit exceeds To Pay by ₹1 (23,831 vs 23,830; 31,600 vs 31,599) while `Refunded` prints 0.00. 44061 instead prints `To be Refunded 38.00` (= Deposit − To Pay, consistent). Two label variants: `Refunded ()` vs `To be Refunded`.
4. Header text is **double-struck / overlapped** (UHID, IP Number printed twice with offset; Bill Date and Time interleaved character-by-character). Naive text extraction garbles these values — positional extraction required, uncertain values flagged.
5. `Authorization No` is blank in 35394/39538/43252 and `-` in 43514/44061; `Reference No` is empty in all; `Bill To(1)` holds unexplained values (`1223`, `545`, `ASH`, `-`, `-`).
6. Relationship field varies: `Father Name` (35394, 43252), `Guardian` (39538), `Spouse Name` (43514, 44061); values sometimes `.` or `-`.
7. Alias-code cell stacking/7-char wrap anomaly (one `LB088` row renders `CGHS-` / `LB088-2` / `025`); aliases sometimes kerned with internal spaces (`C GHS-B`). PMIS prefix variant `PMIN…` observed.
8. Patient Payable section repeats department headers — must never be counted twice with the payer section (UI already warns "Department annexures must not be counted twice").
9. Qty semantics vary (pieces, fractional `0.25`, stacked `hr`/`min` durations); Dis (%) is negative on some rows.
10. Column headers appear only on the first page of each department; continuation pages rely on position.

**HTML starter**

11. Both CGHS and Railway sections load with `active` class (duplicate visible screens until nav click).
12. Department tabs hard-coded to 6 names; `OP Pharmacy` has no source data in any sample; real bills carry 12–15 departments.
13. Portal parser is a generic heuristic (explicitly marked as needing scheme-specific mapping); no sample portal paste exists to validate it.
14. Ward notes state the ×1.10/×1.00/×1.15 rules, but nothing computes them; no notion of "identified procedure" exists yet.

**Catalogue**

15. ±5 % ward guideline in the catalogue front matter conflicts with the mandated ×1.10/×1.15 product rules (§4.1).
16. Three rate columns (Non-NABH / NABH / Super Speciality) — the base-rate column is not specified (§8).
17. Catalogue codes (`CN002`, `LB007`) do not match hospital service codes (`2117`, `1056185`) or hospital tariff codes (`N002-2025`); no crosswalk is provided — "identified procedure" matching needs a defined, evidence-backed strategy.

**Cross-cutting**

18. All five bills are CGHS bills; there is no Railway sample bill and no Railway catalogue, so the Railway workflow cannot be exercised end-to-end with current inputs.
19. No sample of the CGHS portal paste format exists.

---

## 6. Proposed minimal application architecture

Keep the existing single-file starter as the UI shell (visual direction and components preserved); add only what the workflows require.

```
Frontend  (existing HTML, wired — no redesign)
  ├─ CGHS page / Railway page (shared component pattern, scheme-scoped ids)
  ├─ portal paste + parse preview (raw text retained verbatim)
  ├─ department annexure tables (evidence column = source page)
  ├─ duplicate-review panel (approve / reject / undo)
  ├─ reconciliation metrics + preview modal → real render
  └─ Saved Bills + Settings
Backend  (local Python service; pdfplumber for PDFs)
  ├─ extraction/      hospital PDF → header, finance, dept sections, line items
  │                    every value carries {value, page, context, confidence, flagged}
  ├─ rates/cghs.py    CGHS catalogue import + validation (separate store, provenance)
  ├─ rates/railway.py Railway catalogue import (separate store; gated — input missing)
  ├─ claims/          claim assembly: portal body + hospital extraction + annexures
  ├─ pricing/         ward multiplier engine (procedures only, integer paise/Decimal)
  ├─ dupes/           conservative duplicate detection (identity keys only)
  ├─ render/          final A4 claim PDF (reportlab-class renderer)
  └─ storage/         encrypted local claim store (SQLite + per-record key)
```

Rules enforced by construction:

- **Money:** integer paise / `Decimal` only; no floats anywhere in totals or multipliers.
- **Scheme isolation:** CGHS and Railway rate stores, claim outputs and rule sets are separate modules with no shared rate path; hospital PDF extraction is format-level only and carries no scheme rules.
- **Ward multipliers:** General = base × 1.10, Semi-Private = × 1.00, Private = base × 1.15, applied **only** to procedures identified in the rate catalogue; never to medicines, injections, pharmacy, consumables, investigations, consultations, or room rent.
- **Evidence & review:** every extracted value keeps page + context; low-confidence or conflicting values are flagged for human review rather than auto-resolved; raw portal paste is stored verbatim.
- **Exclusions:** no Fresh/New Empanelment rules; no settlement, CRM, inventory, analytics, employee, or SaaS modules.

---

## 7. Exact implementation phases (execution order)

| Phase | Deliverable | Depends on |
|-------|-------------|------------|
| **0** | This audit document (no code) | — |
| **1** | Project skeleton: backend service + frontend wiring scaffold; money (paise/Decimal) and evidence/flag primitives; storage schema | 0 |
| **2** | CGHS rate catalogue importer: 1998 records → validated table with provenance (file, page, Sr. No), duplicate/blank checks, speciality-label normalization | 1 |
| **3** | Hospital PDF extraction engine: header fields, financial summary, department sections, line items (HSN/PMIS/alias parsed out), payer vs patient sections; golden tests reconciling all 5 sample bills (dept totals, Grand Total, ₹1 anomalies flagged) | 1 |
| **4** | CGHS portal-paste intake: raw retention + scheme parser + preview table + Portal claim total (validation sample pending, §8) | 1 |
| **5** | Ward multiplier engine: ×1.10/×1.00/×1.15 on catalogue-identified procedures only, paise-exact, with per-row multiplier evidence; explicit exclusion list (medicines, injections, pharmacy, consumables, investigations, consultations, room rent) | 2, 3 |
| **6** | Duplicate medicine/consumable detection + review UI: conservative identity keys (code, name, ingredient, strength, form, pack, unit, payer group) — never merge across different strengths/formulations/units/payer groups; approve/reject/undo with original-row history | 3 |
| **7** | CGHS claim assembly + reconciliation UI: portal body + hospital bill + annexures; wire the 4 reconciliation metrics; department annexure tabs populated from extraction | 3, 4, 5, 6 |
| **8** | Final claim PDF generation (A4 portrait): preview modal → real render; Settings (hospital profile) persisted into the output | 7 |
| **9** | Saved claims: encrypted local storage, Saved Bills screen, draft save/load, New claim reset | 7 |
| **10** | Railway workflow: separate Railway rate import, Railway claim output, isolation tests (no CGHS rate/rule contamination) | 1–9 + **Railway catalogue (§8)** |
| **11** | Release packaging (ZIP) and end-to-end pass on all 5 sample bills | review of phases 1–9 |

Phases 1–9 are implementable with the current inputs. Phase 10 is gated on the missing Railway catalogue; phase 11 waits for Phase 0 review.

---

## 8. Missing inputs that genuinely prevent implementation

1. **Railway rate catalogue** — required for any Railway rate lookup or Railway claim output (Phase 10). Until provided, the Railway screen stays a data-entry shell; CGHS data must never be substituted.
2. **Sample CGHS portal paste** — required to validate the portal parser (Phase 4 can be built against a documented schema, but cannot be verified without a real sample).
3. **Base-rate column decision** — the CGHS catalogue offers Non-NABH / NABH / Super Speciality rates for the same code; the specification says "Semi-Private procedure base rate" (singular). The column must be chosen explicitly; the application will not silently pick one.
4. **Definition of "identified procedures" for the ward multiplier** — a crosswalk strategy between hospital service/tariff codes and catalogue codes is needed (or an explicit rule, e.g. "any line whose description matches a catalogue procedure"), because hospital codes (`2117`, `N002-2025`) do not match catalogue codes (`CN002`).
5. **Final claim PDF template** — only the HTML preview sketch exists; the required annexure ordering/letterhead for the generated claim should be confirmed before Phase 8 (non-blocking for Phases 1–7).

*Not blocking:* absence of Railway sample bills, absence of an Empanelment-related input (excluded by scope), and the absence of any prior-project code (this is a fresh start).

---

**Phase 0 complete — awaiting review before implementation begins.**
