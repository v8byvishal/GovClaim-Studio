"""Extraction result models (Phase 2).

Every extracted value keeps: normalized value, raw source text, page,
context evidence, confidence and a review flag. Warnings preserve
discrepancies — values are never altered to make totals match.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional

from ..money import from_paise, money_str
from ..models import DepartmentLineItem, FinancialSummary, PatientAdmissionDetails

__all__ = ["ExtractedValue", "ExtractedWarning", "ExtractedItem", "ExtractionResult"]


@dataclass
class ExtractedValue:
    """One field extracted from the PDF, with full source evidence."""
    value: Optional[str] = None   # normalized value; None = not found (never invented)
    raw: str = ""                 # verbatim extracted text
    page: Optional[int] = None
    context: str = ""             # snippet / positional evidence
    confidence: str = "high"      # high | medium | low
    review: bool = False          # needs human review
    note: str = ""
    # Phase 9.6 — layered extraction metadata:
    method: str = "text"          # label_walk | line_scan | layout | ocr | missing
    parts: dict = field(default_factory=dict)   # sub-parts (date/time, bpl status/number)
    alternatives: list = field(default_factory=list)  # competing raw values (flagged)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ExtractedWarning:
    """Explicit discrepancy / uncertainty. Source amounts are never changed."""
    code: str
    message: str
    page: Optional[int] = None
    context: str = ""
    severity: str = "warning"     # info | warning | error
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ExtractedItem:
    """A department line item with preservation + QC metadata."""
    department: str
    section: str                  # payer | patient_payable
    sl_no: str = ""
    service_code: str = ""
    description_raw: str = ""     # full name cell text, verbatim
    item_name: str = ""           # name with HSN/PMIS refs removed (derived)
    hsn: str = ""
    pmis_reference: str = ""
    alias_parts: list = field(default_factory=list)   # 3-line alias cell, verbatim parts
    doctor_raw: str = ""
    start_date_raw: str = ""
    end_date_raw: str = ""
    qty_raw: str = ""
    unit: str = ""
    qty: Optional[str] = None     # Decimal as string when numeric
    unit_rate_raw: str = ""
    unit_rate: Optional[str] = None
    discount_pct_raw: str = ""
    amount_raw: str = ""
    amount: Optional[str] = None
    raw_text: str = ""            # original source line(s), verbatim
    source_page: Optional[int] = None
    confidence: str = "high"      # high | medium | low
    review: str = "ok"            # ok | review
    check: str = "no_check"       # amount_match | amount_mismatch | no_check
    group_name: str = ""          # sub-group / date group label

    def to_dict(self) -> dict:
        return asdict(self)

    def to_line_item(self, scheme: str) -> DepartmentLineItem:
        from decimal import Decimal
        return DepartmentLineItem(
            scheme=scheme,
            department=self.department,
            section=self.section,
            sl_no=self.sl_no,
            service_code=self.service_code,
            description_raw=self.description_raw,
            hsn=self.hsn,
            pmis_reference=self.pmis_reference,
            alias_code_raw="\n".join(self.alias_parts),
            doctor_raw=self.doctor_raw,
            start_date_raw=self.start_date_raw,
            end_date_raw=self.end_date_raw,
            qty_raw=self.qty_raw,
            qty=Decimal(self.qty) if self.qty else None,
            unit_rate_raw=self.unit_rate_raw,
            unit_rate=Decimal(self.unit_rate) if self.unit_rate else None,
            discount_pct_raw=self.discount_pct_raw,
            amount_raw=self.amount_raw,
            amount=Decimal(self.amount) if self.amount else None,
            source_page=self.source_page,
        )


@dataclass
class ExtractionResult:
    """Full result of extracting one hospital bill PDF."""
    source_file: str
    sha256: str
    page_count: int
    scheme: str = "cghs"
    patient: dict = field(default_factory=dict)     # field -> ExtractedValue
    bill: dict = field(default_factory=dict)        # field -> ExtractedValue
    finance_fields: dict = field(default_factory=dict)   # label -> ExtractedValue
    finance: Optional[FinancialSummary] = None
    page1_summary: list = field(default_factory=list)    # dept summary rows (page 1)
    departments: list = field(default_factory=list)      # dicts w/ name, section, items, printed totals
    totals: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)         # list[ExtractedWarning]
    stats: dict = field(default_factory=dict)
    # Phase 9.6 — universal 11-field patient schema + format recognition:
    primary: dict = field(default_factory=dict)     # PRIMARY_FIELDS -> ExtractedValue
    format: dict = field(default_factory=dict)      # format_detect.analyze_document()

    def to_dict(self) -> dict:
        return {
            "source": {
                "filename": self.source_file,
                "sha256": self.sha256,
                "pages": self.page_count,
                "scheme": self.scheme,
            },
            "patient": {k: v.to_dict() for k, v in self.patient.items()},
            "bill": {k: v.to_dict() for k, v in self.bill.items()},
            "finance": {
                "fields": {k: v.to_dict() for k, v in self.finance_fields.items()},
                "normalized": self.finance.to_dict() if self.finance else None,
            },
            "page1_summary": self.page1_summary,
            "departments": [
                {
                    "name": d["name"],
                    "section": d["section"],
                    "pages": d["pages"],
                    "printed_subtotals": d["printed_subtotals"],
                    "printed_dept_total": d["printed_dept_total"],
                    "computed_total": money_str(from_paise(d["computed_paise"])),
                    "items": [i.to_dict() for i in d["items"]],
                }
                for d in self.departments
            ],
            "totals": self.totals,
            "warnings": [w.to_dict() for w in self.warnings],
            "stats": self.stats,
            "primary": {k: v.to_dict() for k, v in self.primary.items()},
            "format": self.format,
        }
