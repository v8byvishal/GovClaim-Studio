"""Scheme-separated data models for GovClaim Studio (Phase 1 foundation).

Design rules:
- Two schemes only: CGHS and Railway. Models never share rate data.
- All monetary values are Decimal (paise-quantised); see app.money.
- Source values are preserved: raw printed strings are kept alongside
  parsed values, and discrepancies are flagged, never silently corrected.
- Every extracted field can carry Evidence (file, page, context).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from .money import money_str, parse_money, quantize_paise

# Money-valued fields per nested model, used when reloading from JSON storage.
_FINANCE_MONEY_FIELDS = (
    "service_amount", "total_discount", "amount_after_discount", "bill_of_supply",
    "tax_invoice", "total_payable", "authorization_amount", "deposit_cash",
    "deposit_non_cash", "deposit_total", "to_pay_cash", "to_pay_non_cash",
    "to_pay_total", "refunded", "net_payable", "exact_department_sum",
)
_LINE_MONEY_FIELDS = ("qty", "unit_rate", "amount")
_RECON_MONEY_FIELDS = (
    "hospital_bill_total", "portal_claim_total", "payer_payable",
    "patient_payable", "department_annexure_total",
)


def _to_decimal(value):
    """Reload a money field: keep Decimal, parse printed strings, keep None."""
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    return parse_money(str(value))


def _discrepancy_from(data):
    """Rebuild a Discrepancy (with optional Evidence) from stored JSON."""
    if isinstance(data, Discrepancy):
        return data
    data = dict(data)
    ev = data.pop("evidence", None)
    return Discrepancy(evidence=Evidence(**ev) if ev else None, **data)

SCHEMES = ("cghs", "railway")
WARD_CATEGORIES = ("general", "semi", "private")

# Departments expected in hospital-bill annexures (pharmacy & consumables).
ANNEXURE_DEPARTMENTS = (
    "IP Pharmacy",
    "OP Pharmacy",
    "OT Pharmacy",
    "Cathlab Consumables",
    "OT Consumables",
    "Ward Consumables",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return money_str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


# ---------------------------------------------------------------------------
# Evidence & shared value objects
# ---------------------------------------------------------------------------

@dataclass
class Evidence:
    """Where a value came from. Context is a verbatim snippet, never edited."""
    source_file: str
    page: Optional[int] = None
    context: str = ""
    note: str = ""

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


@dataclass
class Discrepancy:
    """A printed inconsistency preserved for human review (never auto-fixed)."""
    field: str
    printed_a: str
    printed_b: str
    detail: str
    evidence: Optional[Evidence] = None

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


# ---------------------------------------------------------------------------
# Patient / admission & hospital bill
# ---------------------------------------------------------------------------

@dataclass
class PatientAdmissionDetails:
    patient_name: str = ""
    age_raw: str = ""          # printed form, e.g. "83Yr 6Mth 21Days"
    sex: str = ""
    uhid: str = ""
    ip_number: str = ""
    bpl: str = ""             # Phase 9.6: BPL status / number (if printed)
    doctor: str = ""
    speciality: str = ""
    ward_name: str = ""
    bed_no: str = ""
    ward_bed: str = ""             # combined "Ward / bed" field from the UI
    doa_raw: str = ""          # admission date/time as printed
    dod_raw: str = ""          # discharge date/time as printed
    relation_label: str = ""   # Father Name / Guardian / Spouse Name (varies)
    relation_value: str = ""
    address: str = ""
    pan: str = ""
    bill_to: str = ""
    reference_no: str = ""
    gstin: str = ""
    billing_type: str = ""
    authorization_no: str = ""
    tpa_corporate: str = ""
    employer_name: str = ""
    evidence: dict = field(default_factory=dict)  # field name -> Evidence

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


@dataclass
class HospitalBillInfo:
    bill_number: str = ""
    bill_date_raw: str = ""
    bill_time_raw: str = ""
    document_type: str = ""        # e.g. "In Patient Bill - Bill of Supply"
    page_count: int = 0
    hospital_footer: str = ""      # e.g. "APOLLO SAGE HOSPITAL"
    payer_code: str = ""           # e.g. "999311" (constant on dept headers)
    departments: list = field(default_factory=list)  # page-1 summary order
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


# ---------------------------------------------------------------------------
# Department-wise line items
# ---------------------------------------------------------------------------

@dataclass
class DepartmentLineItem:
    """One printed line from a hospital bill department section.

    Raw printed strings are always kept; parsed Decimals are optional and
    must be derived from the raws without altering them.
    """
    scheme: str                     # "cghs" | "railway"
    department: str
    section: str                    # "payer" | "patient_payable"
    sl_no: str = ""
    service_code: str = ""
    description_raw: str = ""
    hsn: str = ""
    pmis_reference: str = ""
    alias_code_raw: str = ""        # stacked alias cell, verbatim
    doctor_raw: str = ""
    start_date_raw: str = ""
    end_date_raw: str = ""
    qty_raw: str = ""               # pieces or duration text ("1051hr")
    qty: Optional[Decimal] = None
    unit_rate_raw: str = ""
    unit_rate: Optional[Decimal] = None
    discount_pct_raw: str = ""
    amount_raw: str = ""
    amount: Optional[Decimal] = None
    source_page: Optional[int] = None
    evidence: Optional[Evidence] = None

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


# ---------------------------------------------------------------------------
# Financial summary (bill page 2)
# ---------------------------------------------------------------------------

@dataclass
class FinancialSummary:
    """Printed financial summary. Both the printed values and any exact
    (paise-level) computed totals are kept; differences become Discrepancies."""
    service_amount: Optional[Decimal] = None
    total_discount: Optional[Decimal] = None
    amount_after_discount: Optional[Decimal] = None
    bill_of_supply: Optional[Decimal] = None
    tax_invoice: Optional[Decimal] = None
    total_payable: Optional[Decimal] = None
    authorization_amount: Optional[Decimal] = None
    authorization_payer_name: str = ""
    deposit_cash: Optional[Decimal] = None
    deposit_non_cash: Optional[Decimal] = None
    deposit_total: Optional[Decimal] = None
    to_pay_cash: Optional[Decimal] = None
    to_pay_non_cash: Optional[Decimal] = None
    to_pay_total: Optional[Decimal] = None
    refunded: Optional[Decimal] = None
    refunded_label: str = ""        # "Refunded ()" | "To be Refunded"
    net_payable: Optional[Decimal] = None
    amount_in_words: str = ""
    raw: dict = field(default_factory=dict)          # label -> printed string
    exact_department_sum: Optional[Decimal] = None   # paise-exact, if computed
    discrepancies: list = field(default_factory=list)  # list[Discrepancy]
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


# ---------------------------------------------------------------------------
# Portal paste (CGHS claim body from the portal; Railway optional)
# ---------------------------------------------------------------------------

@dataclass
class PortalClaimPaste:
    scheme: str
    raw_text: str = ""              # verbatim — never rewritten
    rows: list = field(default_factory=list)  # parsed preview rows
    row_count: int = 0
    unparsed_lines: int = 0
    parse_status: str = "not_parsed"  # not_parsed | parsed | no_rows
    pasted_at: str = field(default_factory=_now_iso)
    # Phase 3: evidenced, non-destructive parse of the portal paste.
    lines: list = field(default_factory=list)   # every line: n/offset/text/status
    fields: list = field(default_factory=list)  # scalar fields (empty until a
                                                # real portal sample exists)
    unrecognized: list = field(default_factory=list)  # retained verbatim
    corrections: list = field(default_factory=list)   # user corrections,
                                                      # separate from originals
    row_total: Optional[str] = None              # printed-style total, paise-exact
    mapping_status: str = "awaiting_sample"      # scalar mappings pending sample

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


# ---------------------------------------------------------------------------
# Rate catalogue records (kept separate per scheme)
# ---------------------------------------------------------------------------

@dataclass
class RateCatalogueRecord:
    """One CGHS catalogue row. All three printed rate columns are retained.
    There is intentionally NO base-rate column and NO ward multiplier here —
    the base column must be confirmed by the user in a later phase."""
    scheme: str                     # "cghs" (Railway records do not exist yet)
    sr: int
    code: str
    description: str
    rate_non_nabh_raw: str
    rate_nabh_raw: str
    rate_super_speciality_raw: str
    speciality: str
    source_file: str
    source_page: Optional[int] = None

    @property
    def rate_non_nabh(self) -> Decimal:
        return quantize_paise(Decimal(self.rate_non_nabh_raw))

    @property
    def rate_nabh(self) -> Decimal:
        return quantize_paise(Decimal(self.rate_nabh_raw))

    @property
    def rate_super_speciality(self) -> Decimal:
        return quantize_paise(Decimal(self.rate_super_speciality_raw))

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


# ---------------------------------------------------------------------------
# Duplicate review & reconciliation
# ---------------------------------------------------------------------------

@dataclass
class DuplicateReviewDecision:
    """Conservative duplicate-review record. Merging across different
    strengths / formulations / units / payer groups is never allowed;
    a decision here only records a human review outcome."""
    scheme: str
    candidate_id: str
    identity: dict = field(default_factory=dict)  # code, name, strength, form, pack, unit, payer_group
    decision: str = "pending"       # pending | approved | rejected | kept_separate
    decided_at: Optional[str] = None
    decided_by: str = "user"
    original_rows: list = field(default_factory=list)  # source references, preserved
    note: str = ""
    # Phase 4: reversible merge + audit history. The merged result is a
    # SEPARATE object linked to every source row (originals never modified);
    # status="undone" keeps the decision visible but never re-applies it.
    status: str = "active"          # active | undone
    merged: Optional[dict] = None   # merged result w/ links to source rows
    history: list = field(default_factory=list)  # [{action, at, by, note}]

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


@dataclass
class ReconciliationResult:
    scheme: str
    hospital_bill_total: Optional[Decimal] = None   # from hospital PDF
    portal_claim_total: Optional[Decimal] = None    # from pasted portal rows
    payer_payable: Optional[Decimal] = None
    patient_payable: Optional[Decimal] = None
    department_annexure_total: Optional[Decimal] = None
    status: str = "incomplete"      # incomplete | reconciled | flagged
    discrepancies: list = field(default_factory=list)  # list[Discrepancy]
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))


# ---------------------------------------------------------------------------
# Claim documents (scheme-separated top-level models)
# ---------------------------------------------------------------------------

@dataclass
class ClaimDocument:
    """Base claim document. Scheme-specific subclasses fix the scheme so a
    CGHS claim can never carry Railway data and vice versa."""
    scheme: str
    claim_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    status: str = "draft"           # draft | ready | generated (later phases)
    # HFOS-style saved-bill revisions: re-saving an OPEN bill keeps the
    # same claim_id and created_at, bumps `revision` by one, and appends
    # the previous document (snapshot minus its history) to
    # `revision_history` — every prior revision stays reviewable.
    revision: int = 1
    revision_history: list = field(default_factory=list)  # list[dict]
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)
    title: str = ""
    ward_category: str = "semi"     # selection only — no multiplier applied in Phase 1
    patient: PatientAdmissionDetails = field(default_factory=PatientAdmissionDetails)
    bill: HospitalBillInfo = field(default_factory=HospitalBillInfo)
    finance: FinancialSummary = field(default_factory=FinancialSummary)
    portal_paste: Optional[PortalClaimPaste] = None
    # CGHS-first bill sheet: the editable rows persisted with the draft
    # ("Load Into Bill" from the portal parse + manual rows). Plain dicts
    # (code/qty/adj_factor/rate evidence/overrides/department); rates in
    # them are evidence or explicit user edits — never server defaults.
    bill_rows: list = field(default_factory=list)          # list[dict]
    line_items: list = field(default_factory=list)          # list[DepartmentLineItem]
    duplicate_decisions: list = field(default_factory=list) # list[DuplicateReviewDecision]
    reconciliation: Optional[ReconciliationResult] = None
    rate_catalogue_status: str = ""  # informational; set by scheme store
    # Phase 2: hospital-PDF extraction snapshot (originals) + user corrections
    # recorded separately — source values are never overwritten in place.
    extraction: Optional[dict] = None
    corrections: list = field(default_factory=list)         # list[dict]
    # Phase 3: portal-vs-hospital source conflicts (both values + sources
    # preserved; flagged for review, never merged into one value).
    source_conflicts: list = field(default_factory=list)    # list[dict]
    # Phase 5: manual CGHS catalogue mappings (human-approved, with full
    # history). Plain dicts; validated against a fresh deterministic match
    # at save time. No rate is ever auto-assigned or auto-approved.
    rate_mappings: list = field(default_factory=list)       # list[dict]
    # Phase 6: crosswalk CSV import audit log (batch provenance: source,
    # date, preview summary). Server-stamped via the import endpoint;
    # travels with the draft like rate_mappings.
    crosswalk_imports: list = field(default_factory=list)   # list[dict]
    # Phase 9.5 (Railway only — rejected for CGHS at save time):
    # manual items ("Add New Item / Code"), approved row corrections
    # (original + corrected values, never overwriting extraction) and
    # safe voids (reason + user + timestamp; rows are never deleted).
    railway_manual_items: list = field(default_factory=list)  # list[dict]
    railway_corrections: list = field(default_factory=list)   # list[dict]
    railway_voids: list = field(default_factory=list)         # list[dict]

    def touch(self) -> None:
        self.updated_at = _now_iso()

    def to_dict(self) -> dict:
        return _jsonable(asdict(self))

    @classmethod
    def from_dict(cls, data: dict) -> "ClaimDocument":
        """Rebuild a claim from stored JSON (money strings -> Decimal)."""
        data = dict(data)
        data.pop("scheme", None)  # enforced by subclass
        patient = PatientAdmissionDetails(**data.pop("patient", {}))
        bill = HospitalBillInfo(**data.pop("bill", {}))

        finance_raw = dict(data.pop("finance", {}))
        for key in _FINANCE_MONEY_FIELDS:
            if key in finance_raw:
                finance_raw[key] = _to_decimal(finance_raw[key])
        finance_raw["discrepancies"] = [
            _discrepancy_from(d) for d in finance_raw.get("discrepancies", [])
        ]
        finance = FinancialSummary(**finance_raw)

        portal = data.pop("portal_paste", None)
        portal_model = PortalClaimPaste(**portal) if portal else None

        items = []
        for d in data.pop("line_items", []):
            d = dict(d)
            for key in _LINE_MONEY_FIELDS:
                if key in d:
                    d[key] = _to_decimal(d[key])
            items.append(DepartmentLineItem(**d))

        decisions = [DuplicateReviewDecision(**d) for d in data.pop("duplicate_decisions", [])]

        recon_raw = data.pop("reconciliation", None)
        recon = None
        if recon_raw:
            recon_raw = dict(recon_raw)
            for key in _RECON_MONEY_FIELDS:
                if key in recon_raw:
                    recon_raw[key] = _to_decimal(recon_raw[key])
            recon_raw["discrepancies"] = [
                _discrepancy_from(d) for d in recon_raw.get("discrepancies", [])
            ]
            recon = ReconciliationResult(**recon_raw)

        return cls(
            patient=patient, bill=bill, finance=finance,
            portal_paste=portal_model, line_items=items,
            duplicate_decisions=decisions, reconciliation=recon, **data,
        )


@dataclass
class CGHSClaim(ClaimDocument):
    """CGHS claim — uses only the CGHS rate catalogue (Phase 1: imported,
    base column not yet selected)."""
    scheme: str = "cghs"

    def __post_init__(self):
        self.scheme = "cghs"


@dataclass
class RailwayClaim(ClaimDocument):
    """Railway claim — separate workflow. No CGHS rates are ever attached;
    Railway rate import stays pending until its catalogue is supplied."""
    scheme: str = "railway"
    rate_catalogue_status: str = "pending_catalogue"

    def __post_init__(self):
        self.scheme = "railway"
        self.rate_catalogue_status = "pending_catalogue"


def new_claim(scheme: str) -> ClaimDocument:
    """Factory that keeps scheme selection in one place."""
    if scheme == "cghs":
        return CGHSClaim()
    if scheme == "railway":
        return RailwayClaim()
    raise ValueError(f"unknown scheme: {scheme!r}")
