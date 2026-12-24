"""Hospital bill PDF extraction (Phase 2).

`extract_bill(path, scheme)` orchestrates: header, page-1 summary,
page-2 financials, department line items across all pages, then full
reconciliation. Every value keeps raw text + page evidence; discrepancies
become warnings and source amounts are never modified.
"""
from __future__ import annotations

import hashlib
import io
import os
from decimal import Decimal
from typing import Optional, Union

import pdfplumber

from ..money import parse_money
from ..models import Discrepancy, FinancialSummary
from .models import ExtractedValue, ExtractedWarning, ExtractionResult
from .header import extract_header
from .finance import parse_money_line, find_section_totals
from .departments import extract_page1_summary, extract_departments
from .reconcile import reconcile

__all__ = ["extract_bill", "ExtractionResult"]


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_DISCREPANCY_CODES = {
    "service_amount_rounding", "payer_total_mismatch", "patient_total_mismatch",
    "authorization_vs_payer_mismatch", "to_pay_vs_patient_mismatch",
    "deposit_to_pay_mismatch", "grand_total_mismatch", "finance_field_mismatch",
    "grand_vs_service_mismatch", "page1_dept_mismatch", "dept_total_mismatch",
    "group_subtotal_mismatch",
}


def _build_finance(fields: dict, page1_sum_paise: int,
                   warnings: list) -> Optional[FinancialSummary]:
    required = ("service_amount", "total_discount", "service_amount_after_discount",
                "bill_of_supply", "tax_invoice", "total_payable_amount")
    for key in required:
        if not fields.get(key) or not fields[key].value:
            warnings.append(ExtractedWarning(
                code="missing_finance_field",
                message=f"Financial summary field '{key}' not found on page 2.",
                page=2, severity="error"))
            return None

    def val(key) -> Optional[Decimal]:
        ev = fields.get(key)
        if ev and ev.value:
            try:
                return parse_money(ev.value)
            except ValueError:
                return None
        return None

    def side(w, *names):
        for n in names:
            if w.details.get(n):
                return str(w.details[n])
        return ""

    discrepancies = [
        Discrepancy(
            field=w.code,
            printed_a=side(w, "printed", "left", "authorization", "to_pay", "deposit"),
            printed_b=side(w, "computed", "right", "payer_payable_total",
                           "patient_payable_total"),
            detail=w.message,
        )
        for w in warnings if w.code in _DISCREPANCY_CODES
    ]
    refund_ev = fields.get("refund")
    return FinancialSummary(
        service_amount=val("service_amount"),
        total_discount=val("total_discount"),
        amount_after_discount=val("service_amount_after_discount"),
        bill_of_supply=val("bill_of_supply"),
        tax_invoice=val("tax_invoice"),
        total_payable=val("total_payable_amount"),
        authorization_amount=val("authorization_amount"),
        authorization_payer_name=(fields["authorization_payer"].value
                                  if fields.get("authorization_payer") else ""),
        deposit_cash=val("deposit_cash"),
        deposit_non_cash=val("deposit_non_cash"),
        deposit_total=val("deposit"),
        to_pay_cash=val("to_pay_cash"),
        to_pay_non_cash=val("to_pay_non_cash"),
        to_pay_total=val("to_pay"),
        refunded=val("refund"),
        refunded_label=("To be Refunded"
                        if refund_ev and "To be Refunded" in refund_ev.raw else
                        ("Refunded ()" if refund_ev else "")),
        net_payable=val("net_payable"),
        amount_in_words=(fields["amount_in_words"].value
                         if fields.get("amount_in_words") else ""),
        exact_department_sum=Decimal(page1_sum_paise) / 100,
        discrepancies=discrepancies,
        evidence={"page1_department_sum": format_page1(page1_sum_paise),
                  "service_amount_raw": fields["service_amount"].raw},
    )


def format_page1(paise: int) -> str:
    from ..money import money_str, from_paise
    return money_str(from_paise(paise))


def extract_bill(source: Union[str, os.PathLike, bytes, bytearray, io.IOBase],
                 scheme: str = "cghs",
                 filename: Optional[str] = None) -> ExtractionResult:
    """Extract one hospital bill PDF into a fully evidenced result.

    `source` may be a filesystem path, raw PDF bytes, or an open binary
    stream (e.g. ``io.BytesIO``). Bytes and internal streams are never
    written to disk — uploaded patient PDFs stay in memory. SHA-256 is
    always computed over the exact PDF bytes; `filename` (when given)
    overrides the recorded source name, e.g. the client's upload name.
    """
    warnings: list = []
    owned_stream = None

    if isinstance(source, (str, os.PathLike)):
        path = os.fspath(source)
        name = filename or os.path.basename(path)
        digest = _sha256(path)
        target = path                      # pdfplumber opens (and closes) paths
    else:
        if isinstance(source, (bytes, bytearray, memoryview)):
            data = bytes(source)
        else:                              # caller-provided file-like object
            pos = source.tell()
            data = source.read()
            source.seek(pos)
        digest = hashlib.sha256(data).hexdigest()
        owned_stream = io.BytesIO(data)    # we own this handle and close it
        name = filename or "upload.pdf"
        target = owned_stream

    try:
        with pdfplumber.open(target) as pdf:
            pages = pdf.pages
            page_count = len(pages)

            patient, bill, header_warnings = extract_header(pages[0])
            warnings.extend(header_warnings)

            page1_summary = extract_page1_summary(pages[0])

            # page 2 financial summary (plain text layer is clean there)
            finance_fields: dict = {}
            if page_count >= 2:
                finance_fields = parse_money_line(pages[1].extract_text() or "",
                                                  page=2)
            else:
                warnings.append(ExtractedWarning(
                    code="missing_finance_page",
                    message="Document has no page 2 — financial summary not found.",
                    page=1, severity="error"))

            section_totals, total_warnings = find_section_totals(pages)
            warnings.extend(total_warnings)

            departments, dept_warnings, _ = extract_departments(pages)
            warnings.extend(dept_warnings)
            if not any(d.get("items") for d in departments):
                # Phase 3: non-Apollo / simpler whitespace-table layouts.
                # The specialised fixed-column parser is tried first; the
                # generic fallback only runs when it found zero line items.
                from .generic import extract_generic_items
                g_departments, g_warnings = extract_generic_items(pages, scheme)
                # Always preserve fallback parser warnings — even when no
                # items were parsed, the reviewer needs to know why.
                warnings.extend(g_warnings)
                if any(d.get("items") for d in g_departments):
                    departments = g_departments
                    warnings.append(ExtractedWarning(
                        code="generic_layout_used",
                        message="Fixed-column Apollo layout not detected — "
                                "used conservative generic table parser; "
                                "review every extracted row before use.",
                        page=1, severity="info"))
                else:
                    warnings.append(ExtractedWarning(
                        code="generic_layout_no_items",
                        message="No item table could be parsed from this PDF; "
                                "no rows were invented. Add items manually "
                                "after reviewing the original PDF.",
                        page=1, severity="warning"))
    finally:
        if owned_stream is not None:
            owned_stream.close()

    page1_sum = sum(
        int(Decimal(r["amount_raw"].replace(",", "")) * 100)
        for r in page1_summary)

    recon_warnings, totals = reconcile(
        page1_summary, departments, finance_fields, section_totals)
    warnings.extend(recon_warnings)

    finance = _build_finance(finance_fields, page1_sum, warnings)

    # stats
    items = [i for d in departments for i in d["items"]]
    stats = {
        "page_count": page_count,
        "department_count": len(departments),
        "item_count": len(items),
        "payer_item_count": sum(1 for i in items if i.section == "payer"),
        "patient_item_count": sum(
            1 for i in items if i.section == "patient_payable"),
        "review_item_count": sum(1 for i in items if i.review == "review"),
        "amount_match_count": sum(1 for i in items if i.check == "amount_match"),
        "amount_mismatch_count": sum(
            1 for i in items if i.check == "amount_mismatch"),
        "no_check_count": sum(1 for i in items if i.check == "no_check"),
        "warning_count": len(warnings),
        "warning_codes": sorted({w.code for w in warnings}),
        "page1_summary_rows": len(page1_summary),
    }

    return ExtractionResult(
        source_file=name,
        sha256=digest,
        page_count=page_count,
        scheme=scheme,
        patient=patient,
        bill=bill,
        finance_fields=finance_fields,
        finance=finance,
        page1_summary=page1_summary,
        departments=departments,
        totals=totals,
        warnings=warnings,
        stats=stats,
    )
