"""Conservative fallback line-item parser for non-Apollo hospital layouts.

Used ONLY when the specialised fixed-column parser (``extract_departments``)
finds zero items. Supports simple whitespace/tab table layouts commonly seen
in synthetic or other hospital bills:

    SL  Code  Description  Qty  Rate  Amount
    1   DP083  Some procedure   2   100.00  200.00

or free-form lines ending with ``qty rate amount``. Repeated running headers
and ``Page N of M`` footers are dropped; multi-line descriptions (including a
description line followed by a numeric tail) are appended verbatim to the
preceding open row. A row with a missing amount is retained as a low-confidence
review row, never silently dropped or given an inferred number. Nothing is
invented when a line cannot be parsed with confidence — such lines become
warnings.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from ..money import parse_money
from .layout import PAGE_FOOTER_RE
from .models import ExtractedItem, ExtractedWarning

__all__ = ["extract_generic_items"]

_MONEY = r"-?[\d,]+\.\d{2}"
_QTY = r"\d+(?:,\d{3})*(?:\.\d+)?"
_CODE = r"[A-Z0-9][A-Z0-9_\-]{1,14}"
# Full table row: [sl] [code] description qty rate amount
_TAB_ROW = re.compile(
    rf"^(?:(?P<sl>\d+)\s+)?(?:(?P<code>{_CODE})\s+)?"
    rf"(?P<desc>.+?)\s+(?P<qty>{_QTY})\s+(?P<rate>{_MONEY})\s+(?P<amount>{_MONEY})$")
# Row whose amount is missing or printed on the next line: [sl] [code] desc qty rate
_PARTIAL_ROW = re.compile(
    rf"^(?:(?P<sl>\d+)\s+)?(?:(?P<code>{_CODE})\s+)?"
    rf"(?P<desc>.+?)\s+(?P<qty>{_QTY})\s+(?P<rate>{_MONEY})$")
# First line of a long description that continues on the next line (no trailing numbers)
_ROW_START = re.compile(
    rf"^(?:(?P<sl>\d+)\s+)?(?:(?P<code>{_CODE})\s+)?"
    rf"(?P<desc>[A-Za-z][A-Za-z0-9 &/(),.\-]*)$")
_SINGLE_MONEY = re.compile(rf"^(?P<amount>{_MONEY})$")
_RUNNING_HEADER = re.compile(
    r"^\s*(?:sl\.?\s*(?:no|#)?|code|description|particulars|item|qty|"
    r"quantity|rate|unit\s*rate|amount|page\s+\d)", re.I)
_DEPT_LINE = re.compile(
    r"^(?P<name>[A-Za-z][A-Za-z &/(),.\-]{2,70}?)\s*\(\s*(?P<dcode>\d{5,8})\s*\)$")
_SECTION_LINE = re.compile(
    r"^(?:PHARMACY|CONSUMABLES|ICU|HDU|WARD|CONSULTATION|INVESTIGATIONS|"
    r"CATHLAB|OT|PATIENT\s+PAYABLE|PAYER\s+PAYABLE)\b", re.I)


def _decimal(text: str) -> Optional[Decimal]:
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


def extract_generic_items(pages: list, scheme: str = "cghs") -> tuple:
    """Return (departments, warnings) for simple text-table hospital bills."""
    departments: list = []
    warnings: list = []
    dept: Optional[dict] = None
    open_row: Optional[dict] = None
    pending_start: Optional[dict] = None
    section = "payer"

    def warn(code: str, message: str, page, context: str):
        warnings.append(ExtractedWarning(
            code=code, message=message, page=page, context=context[:160]))

    def make_row(page, sl, code, desc, qty, rate, amount, discount, raw_text,
                 pending_amount=False, amount_continuation=False):
        return {
            "page": page, "sl": sl, "code": code, "desc": desc.strip(),
            "qty": qty, "rate": rate, "amount": amount, "discount": discount,
            "raw_text": raw_text,
            "pending_amount": pending_amount,
            "amount_continuation": amount_continuation,
        }

    def close_row():
        nonlocal open_row
        if open_row is None:
            return
        if dept is None:
            warn("generic_row_without_department",
                 "Parsed a row before any department header — row retained "
                 "in an anonymous section for review.",
                 open_row["page"], open_row["raw_text"])
            departments.append({
                "name": "(unlabeled)", "code": "", "section": section,
                "pages": [open_row["page"]], "items": [],
                "printed_subtotals": [], "printed_dept_total": None,
                "computed_paise": 0,
            })
        amt = _decimal(open_row["amount"])
        rate = _decimal(open_row["rate"])
        qty = _decimal(open_row["qty"])
        problems = []
        if not open_row["desc"]:
            problems.append("missing description")
        if amt is None:
            problems.append("missing hospital amount — no amount inferred")
            warn("generic_missing_amount",
                 "Source row has quantity and rate but no printed amount; "
                 "retained for manual review with NO computed amount.",
                 open_row["page"], open_row["raw_text"])
        check = "no_check"
        if amt is not None and rate is not None and qty is not None:
            expected = (qty * rate * (Decimal(1) +
                        (_decimal(open_row["discount"] or "0") or Decimal(0)) /
                        Decimal(100))).quantize(Decimal("0.01"),
                                                rounding=ROUND_HALF_UP)
            check = "amount_match" if int(expected * 100) == int(amt * 100) \
                else "amount_mismatch"
            if check == "amount_mismatch":
                problems.append("hospital amount arithmetic mismatch")
        if open_row.get("amount_continuation"):
            problems.append("amount printed on a continuation line — confirm")
        item = ExtractedItem(
            department=dept["name"] if dept else "(unlabeled)",
            section=section,
            sl_no=open_row["sl"],
            service_code=open_row["code"],
            description_raw=open_row["desc"],
            item_name=open_row["desc"],
            qty_raw=open_row["qty"],
            qty=str(qty) if qty is not None else None,
            unit="",
            unit_rate_raw=open_row["rate"],
            unit_rate=str(rate) if rate is not None else None,
            amount_raw=open_row["amount"],
            amount=str(amt) if amt is not None else None,
            raw_text=open_row["raw_text"],
            source_page=open_row["page"],
            confidence="low" if problems else ("medium" if check == "no_check" else "high"),
            review="review" if problems else "ok",
            check=check,
        )
        item.amount_paise = int(amt * 100) if amt is not None else None
        if dept is not None:
            dept["items"].append(item)
            if dept["pages"][-1] != item.source_page:
                dept["pages"].append(item.source_page)
            if item.amount_paise is not None:
                dept["computed_paise"] += item.amount_paise
        open_row = None

    def flush_start():
        nonlocal pending_start
        if pending_start is None:
            return
        warn("generic_unparsed_line",
             "Source line could not be parsed as an item or header; "
             "retained only as a warning, never invented as an item.",
             pending_start["page"], pending_start["raw_text"])
        pending_start = None

    for page_no, page in enumerate(pages, start=1):
        text = page.extract_text() or ""
        for raw in text.splitlines():
            line = re.sub(r"\s+", " ", raw).strip()
            if not line:
                continue
            if PAGE_FOOTER_RE.match(line) or _RUNNING_HEADER.match(line):
                continue
            if re.search(r"patient\s+payable\s+total|payer\s+payable\s+total|"
                         r"grand\s+total|dept\s+(?:sub\s+)?total", line, re.I):
                close_row()
                flush_start()
                continue
            if re.search(r"^\s*patient\s+payable\s*$", line, re.I):
                close_row()
                flush_start()
                section = "patient_payable"
                continue
            if re.match(r"^Name\s*:", line, re.I):  # repeated running header
                continue
            # A new department/section header closes any open row or start.
            # Department lines with a numeric code (e.g. "ICU (999311)") take
            # precedence over generic section-word headers.
            m_dept = _DEPT_LINE.match(line)
            m_dept_label = re.match(r"^Department\s*:\s*(.+)$", line, re.I)
            if m_dept or m_dept_label or _SECTION_LINE.match(line):
                close_row()
                flush_start()
                if not (m_dept or m_dept_label) and _SECTION_LINE.match(line):
                    dept = {"name": line.strip(), "code": "", "section": section,
                            "pages": [page_no], "items": [], "printed_subtotals": [],
                            "printed_dept_total": None, "computed_paise": 0}
                    departments.append(dept)
                    continue
                dname = (m_dept.group("name") if m_dept else
                         m_dept_label.group(1)).strip()
                dcode = m_dept.group("dcode") if m_dept else ""
                dept = {"name": dname, "code": dcode or "", "section": section,
                        "pages": [page_no], "items": [], "printed_subtotals": [],
                        "printed_dept_total": None, "computed_paise": 0}
                departments.append(dept)
                continue

            # Wrapped amount: only accept a single money token when the open
            # row explicitly awaits its amount AND qty × rate matches exactly.
            m_amt = _SINGLE_MONEY.match(line)
            if open_row is not None and open_row.get("pending_amount") and m_amt:
                qty = _decimal(open_row["qty"])
                rate = _decimal(open_row["rate"])
                amt = _decimal(m_amt.group("amount"))
                if qty is not None and rate is not None and amt is not None and \
                        int((qty * rate).quantize(Decimal("0.01")) * 100) == int(amt * 100):
                    open_row["amount"] = m_amt.group("amount")
                    open_row["raw_text"] += "\n" + line
                    open_row["pending_amount"] = False
                    open_row["amount_continuation"] = True
                    close_row()
                    continue

            # Full numeric table row (optionally completing a pending start).
            m = _TAB_ROW.match(line)
            if m:
                close_row()
                desc = m.group("desc").strip()
                sl = (pending_start["sl"] if pending_start else "") or (m.group("sl") or "")
                code = (pending_start["code"] if pending_start else "") or (m.group("code") or "")
                if pending_start:
                    desc = pending_start["desc"] + " " + desc
                    raw_text = pending_start["raw_text"] + "\n" + line
                    pending_start = None
                else:
                    raw_text = line
                open_row = make_row(page_no, sl, code, desc, m.group("qty"),
                                    m.group("rate"), m.group("amount"), "", raw_text)
                continue

            # Row with missing / wrapped amount: retain for review, no inference.
            m_part = _PARTIAL_ROW.match(line)
            if m_part:
                close_row()
                flush_start()
                desc = m_part.group("desc").strip()
                sl = (pending_start["sl"] if pending_start else "") or (m_part.group("sl") or "")
                code = (pending_start["code"] if pending_start else "") or (m_part.group("code") or "")
                if pending_start:
                    desc = pending_start["desc"] + " " + desc
                    raw_text = pending_start["raw_text"] + "\n" + line
                    pending_start = None
                else:
                    raw_text = line
                open_row = make_row(page_no, sl, code, desc, m_part.group("qty"),
                                    m_part.group("rate"), "", "", raw_text,
                                    pending_amount=True)
                continue

            # First line of a multi-line description (no trailing numbers).
            m_start = _ROW_START.match(line)
            if m_start and open_row is None and not m_amt:
                if pending_start is None:
                    pending_start = {
                        "page": page_no, "sl": m_start.group("sl") or "",
                        "code": m_start.group("code") or "",
                        "desc": m_start.group("desc").strip(), "raw_text": line}
                elif len(line) <= 90:
                    pending_start["desc"] = (pending_start["desc"] + " " +
                                             m_start.group("desc")).strip()
                    pending_start["raw_text"] += "\n" + line
                else:
                    flush_start()
                continue

            # Multi-line description continuation (only short non-numeric lines,
            # never a following header/section or a new item row)
            if (open_row is not None and len(line) <= 75
                    and not re.match(r"^\d+\s", line)
                    and not _DEPT_LINE.match(line)
                    and not _SECTION_LINE.match(line)
                    and not re.match(r"^(?:SL|Code|Description|Qty|Rate|Amount)\b", line, re.I)
                    and not re.search(r"\d+\.\d{2}\s*$", line)):
                open_row["desc"] = (open_row["desc"] + " " + line).strip()
                open_row["raw_text"] += "\n" + line
                continue
            flush_start()
            if line and open_row is None:
                warn("generic_unparsed_line",
                     "Source line could not be parsed as an item or header; "
                     "retained only as a warning, never invented as an item.",
                     page_no, line)
    close_row()
    flush_start()
    return departments, warnings
