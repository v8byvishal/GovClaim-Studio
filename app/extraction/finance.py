"""Financial summary extraction (page 2) + section totals across the bill."""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Optional

from ..money import parse_money
from .models import ExtractedValue, ExtractedWarning

__all__ = ["parse_money_line", "find_section_totals"]

_MONEY = r"([\d,]+\.\d{2})"

# label regex -> (field, extra capture groups)
FINANCE_PATTERNS = [
    (rf"^Service Amount\s+{_MONEY}$", "service_amount"),
    (rf"^Total Discount\s+{_MONEY}$", "total_discount"),
    (rf"^Service Amount After Discount \(Bill of Supply\)\s+{_MONEY}$",
     "service_amount_after_discount"),
    (rf"^Tax Invoice\s*:\s*{_MONEY}$", "tax_invoice"),
    (rf"^Total Payable Amount\s+{_MONEY}$", "total_payable_amount"),
    (rf"^Authorization Amount\(1\)\s+(.+?)\s+{_MONEY}$", "authorization_amount"),
    (rf"^Deposit \(Cash:([\d,\.]+),\s*NonCash:([\d,\.]+)\)\s+([\d,\.]+)$", "deposit"),
    (rf"^To Pay \(Cash:([\d,\.]+),\s*NonCash:([\d,\.]+)\)\s+([\d,\.]+)$", "to_pay"),
    (rf"^Refunded \(\)\s+{_MONEY}$", "refund"),
    (rf"^To be Refunded\s+{_MONEY}$", "refund"),
    (rf"^Net Payable\s+{_MONEY}$", "net_payable"),
    (rf"^Amount in words\s*:\s*(.+)$", "amount_in_words"),
    (rf"^Bill of Supply\s*:\s*(\S+)\s+{_MONEY}$", "bill_of_supply"),
]

_SPLIT_PATTERNS = [
    (re.compile(rf"^Deposit \(Cash:([\d,\.]+),\s*NonCash:([\d,\.]+)\)\s+([\d,\.]+)$"), "deposit"),
    (re.compile(rf"^To Pay \(Cash:([\d,\.]+),\s*NonCash:([\d,\.]+)\)\s+([\d,\.]+)$"), "to_pay"),
]
_COMPILED = [(re.compile(p), f) for p, f in FINANCE_PATTERNS]


def _clean_line(line: str) -> str:
    return re.sub(r"\s+", " ", line).strip()


def parse_money_line(text: str, page: Optional[int] = None):
    """Extract finance fields from page-2 text lines."""
    fields: dict = {}
    for raw in text.splitlines():
        line = _clean_line(raw)
        if not line:
            continue
        for rx, field in _COMPILED:
            m = rx.match(line)
            if not m:
                continue
            if field in ("deposit", "to_pay"):
                cash, noncash, total = m.group(1), m.group(2), m.group(3)
                fields[field] = ExtractedValue(
                    value=total, raw=line, page=page, context=line,
                    note=f"cash={cash} non_cash={noncash}",
                )
                fields[f"{field}_cash"] = ExtractedValue(
                    value=cash, raw=cash, page=page, context=line)
                fields[f"{field}_non_cash"] = ExtractedValue(
                    value=noncash, raw=noncash, page=page, context=line)
            elif field == "authorization_amount":
                payer, amount = m.group(1).strip(), m.group(2)
                fields[field] = ExtractedValue(
                    value=amount, raw=line, page=page, context=line, note=f"payer={payer}")
                fields["authorization_payer"] = ExtractedValue(
                    value=payer, raw=payer, page=page, context=line)
            elif field == "bill_of_supply":
                fields["bill_of_supply"] = ExtractedValue(
                    value=m.group(2), raw=line, page=page, context=line,
                    note=f"bill_no={m.group(1)}")
            else:
                value = m.group(1).strip()
                if field == "amount_in_words":
                    value = value.lstrip("`").strip()
                fields[field] = ExtractedValue(
                    value=value or None, raw=line, page=page, context=line,
                    confidence="high" if value else "low",
                    review=not bool(value),
                )
            break
    return fields


def find_section_totals(pages: list) -> tuple:
    """Scan all pages for printed section totals.

    Returns (totals dict, warnings list). totals values are ExtractedValue.
    """
    targets = {
        "payer_payable_total": re.compile(r"Payer Payable Total\s*:\s*([\d,]+\.\d{2})"),
        "patient_payable_total": re.compile(r"Patient Payable\s+Total\s*:\s*([\d,]+\.\d{2})"),
        "grand_total": re.compile(r"Grand Total\s*:\s*([\d,]+\.\d{2})"),
        "patient_section_header": re.compile(r"^Patient Payable$"),
    }
    totals: dict = {}
    warnings: list = []
    for idx, page in enumerate(pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:
            continue
        for raw in text.splitlines():
            line = _clean_line(raw)
            for key in ("payer_payable_total", "patient_payable_total", "grand_total"):
                if key in totals:
                    continue
                m = targets[key].search(line)
                if m:
                    totals[key] = ExtractedValue(
                        value=m.group(1), raw=line, page=idx, context=line)
            if "patient_section_header" not in totals and \
                    targets["patient_section_header"].match(line):
                totals["patient_section_header"] = ExtractedValue(
                    value="Patient Payable", raw=line, page=idx, context=line,
                    note="start of patient-payable section")
    for key in ("payer_payable_total", "patient_payable_total", "grand_total"):
        if key not in totals:
            warnings.append(ExtractedWarning(
                code="missing_printed_total",
                message=f"Printed {key.replace('_', ' ')} not found in document.",
                severity="error"))
    return totals, warnings
