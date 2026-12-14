"""Department sections and line-item extraction.

Line-item pages carry a fixed column layout (Phase 0 audit). Rows are
detected as: pure-digit SL in the SL window + pure-digit service code in the
code window + a money amount in the amount window. Multi-line descriptions,
3-line alias cells and continuation rows are preserved verbatim; nothing is
merged or invented.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from ..money import parse_money, money_str, from_paise


def format_money(paise: int) -> str:
    """Format an integer-paise amount as a printed rupee string."""
    return money_str(from_paise(paise))
from .layout import (page_words, cluster_lines, join_line, window_of, is_money,
                     DATE_GROUP_RE, QTY_RE, DISCOUNT_RE, PAGE_FOOTER_RE)
from .models import ExtractedValue, ExtractedWarning, ExtractedItem

__all__ = ["extract_page1_summary", "extract_departments"]

_DEPT_RE = re.compile(r"^(?P<name>.*?)\(\s*(?P<code>\d{6})\s*\)$")
_SUMMARY_RE = re.compile(
    r"^(?:(?P<sl>\d+)\s+)?(?P<name>.+?)\((?P<code>\d{6})\s*\)\s+(?P<amt>[\d,]+\.\d{2})$")
_HSN_RE = re.compile(r"\(?\s*HSN\s*:?\s*(\d+)\s*\)?", re.IGNORECASE)
_PMIS_RE = re.compile(r"\(?\s*(PMIS|PMIN)\s*:?\s*([A-Z0-9]+)\s*\)?", re.IGNORECASE)
_RUNNING_HEADER_RE = re.compile(r"^Name\s*:.*IP\s*No\s*:.*Bill\s*No\s*:")
_SECTION_HEADER = "Patient Payable"


def extract_page1_summary(page) -> list:
    """Page-1 department summary rows: (page, sl, name, code, amount_raw)."""
    rows = []
    text = page.extract_text() or ""
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        m = _SUMMARY_RE.match(line)
        if m:
            rows.append({
                "page": 1,
                "sl": m.group("sl") or "",
                "name": m.group("name").strip(),
                "code": m.group("code"),
                "amount_raw": m.group("amt"),
            })
    return rows


def _is_row_start(ws: list) -> bool:
    """Row start: digit SL + money amount + (digit code | no code-column word).

    The code-column test separates payer/patient rows (code digits or an
    empty code column) from page-1 summary rows and bed-detail rows (a
    non-digit word sits in the code column).
    """
    if not ws:
        return False
    first = ws[0]
    # SL prints with thousands commas past 999 ("1,000").
    if not (18 <= first["x0"] < 40 and re.fullmatch(r"[\d,]+", first["text"])):
        return False
    has_amount = any(w["x0"] >= 518 and is_money(w["text"]) for w in ws)
    if not has_amount:
        return False
    code_words = [w for w in ws if 40 <= w["x0"] < 75]
    if not code_words:
        return True   # patient section: name starts at x>=75, SL+code glued
    return any(w["text"].isdigit() for w in code_words)


def _last_money(text: str) -> Optional[str]:
    matches = re.findall(r"-?[\d,]+\.\d{2}", text)
    return matches[-1] if matches else None


def _parse_qty(qty_raw: str) -> tuple:
    """Return (qty Decimal|None, unit). Duration tokens (hr/min) kept raw."""
    token = qty_raw.strip()
    if not token:
        return None, ""
    m = re.fullmatch(r"([\d,]+(?:\.\d+)?)(hr|min|hrs|mins)", token, re.IGNORECASE)
    if m:
        return None, m.group(2).lower()
    if re.fullmatch(r"[\d,]+(?:\.\d+)?", token):
        try:
            return Decimal(token.replace(",", "")), ""
        except InvalidOperation:
            return None, ""
    # e.g. "1051hr 47min" or mixed — keep raw, no unit guess beyond tokens
    units = re.findall(r"(hr|min|hrs|mins)", token, re.IGNORECASE)
    if units and all(re.fullmatch(r"[\d,]+(?:\.\d+)?" + u, t, re.IGNORECASE)
                     for t, u in zip(re.findall(r"[\d,]+(?:\.\d+)?\s*(?:hr|min|hrs|mins)",
                                                token, re.IGNORECASE), units)):
        return None, "+".join(sorted({u.lower() for u in units}))
    return None, ""


def _clean_name(name_text: str) -> tuple:
    """Split description into (clean name, hsn, pmis) without losing raw."""
    hsn = ""
    pmis = ""
    m = _HSN_RE.search(name_text)
    if m:
        hsn = m.group(1)
    m = _PMIS_RE.search(name_text)
    if m:
        pmis = m.group(2)
    clean = _HSN_RE.sub(" ", name_text)
    clean = _PMIS_RE.sub(" ", clean)
    clean = re.sub(r"\(\s*\)", "", clean)      # empty parens left behind
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean, hsn, pmis


def _normalize_alias(part: str) -> str:
    compact = part.replace(" ", "")
    if re.fullmatch(r"c?g?h?s-[a-z]", compact, re.IGNORECASE):
        return compact.upper()
    return part.strip()


def extract_departments(pages: list) -> tuple:
    """Walk all pages, building department records with line items.

    Returns (departments, warnings, section_totals_seen).
    """
    departments: list = []
    warnings: list = []
    section = "payer"
    dept: Optional[dict] = None
    row: Optional[dict] = None
    group = ""
    since_subtotal: list = []   # ExtractedItem since last Dept Sub Total
    state = "idle"              # idle | after_dept_header | after_subtotal | after_date | after_group | row_open
    expected_sl = 1             # disambiguates glued SL+code tokens

    def close_row():
        nonlocal row, state, dept
        if row is not None:
            item = _finalize_row(row)
            if dept is None:
                dept = {"name": "(unlabeled)", "code": "", "section": section,
                        "pages": [row["page"]], "items": [], "printed_subtotals": [],
                        "printed_dept_total": None, "computed_paise": 0}
                departments.append(dept)
            item.department = dept["name"]
            item.section = dept["section"]
            dept["items"].append(item)
            since_subtotal.append(item)
            if item.amount_paise is not None:
                dept["computed_paise"] += item.amount_paise
            row = None
        if state == "row_open":
            state = "after_subtotal"

    def close_dept(reason: str = ""):
        nonlocal dept, since_subtotal, state
        if dept is None:
            return
        if dept["printed_dept_total"] is None and dept["items"]:
            warnings.append(ExtractedWarning(
                code="missing_dept_total",
                message=f"Department '{dept['name']}' ({dept['section']}) has items but no "
                        f"printed 'Dept Total' line ({reason}).",
                page=dept["pages"][-1] if dept["pages"] else None,
                context=dept["name"]))
        if not dept["items"]:
            # page-1 phantom headers etc. — drop empty departments
            departments.remove(dept)
        dept = None
        since_subtotal = []
        state = "idle"

    for page_no, page in enumerate(pages, start=1):
        lines = cluster_lines(page_words(page))
        for top, ws in lines:
            text = join_line(ws)
            if not text.strip():
                continue

            # Running page header — skip regardless of state.
            if _RUNNING_HEADER_RE.match(text) or (top < 38 and ws[0]["text"] == "Name"):
                continue

            # Page footer — never part of a row.
            if PAGE_FOOTER_RE.match(text):
                continue

            # Section markers (may share a line with legend text).
            if "Patient Payable Total" in text:
                close_row()
                close_dept("end of patient section")
                state = "idle"
                continue
            if "Payer Payable Total" in text:
                close_row()
                close_dept("end of payer section")
                state = "idle"
                continue
            if "Grand Total" in text:
                continue

            if text.strip() == _SECTION_HEADER:
                section = "patient_payable"
                close_row()
                close_dept("section switch")
                expected_sl = 1
                state = "idle"
                continue
            if text.strip() == "Payer Payable":
                continue

            # Subtotals / department totals
            if text.startswith("Dept Sub Total"):
                close_row()
                printed = _last_money(text)
                if dept is not None and printed is not None:
                    computed = sum(
                        (i.amount_paise for i in since_subtotal if i.amount_paise), 0)
                    printed_paise = int(Decimal(printed.replace(",", "")) * 100)
                    dept["printed_subtotals"].append({
                        "page": page_no, "group": group, "printed": printed,
                        "computed": format_money(computed),
                    })
                    if computed != printed_paise:
                        warnings.append(ExtractedWarning(
                            code="group_subtotal_mismatch",
                            message=(f"Group subtotal mismatch in '{dept['name']}' "
                                     f"(group '{group or '-'}', page {page_no}): "
                                     f"printed {printed} vs computed "
                                     f"{format_money(computed)} "
                                     f"(delta {format_money(printed_paise - computed)})."),
                            page=page_no, context=text,
                            details={"department": dept["name"], "section": dept["section"],
                                     "group": group, "printed": printed,
                                     "computed": format_money(computed),
                                     "delta": format_money(printed_paise - computed)}))
                since_subtotal = []
                state = "after_subtotal"
                continue
            if text.startswith("Dept Total"):
                close_row()
                printed = _last_money(text)
                if dept is not None and printed is not None:
                    printed_paise = int(Decimal(printed.replace(",", "")) * 100)
                    dept["printed_dept_total"] = printed
                    dept["pages"].append(page_no)
                    if dept["computed_paise"] != printed_paise:
                        warnings.append(ExtractedWarning(
                            code="dept_total_mismatch",
                            message=(f"Dept total mismatch in '{dept['name']}' "
                                     f"({dept['section']}, page {page_no}): printed "
                                     f"{printed} vs computed "
                                     f"{format_money(dept['computed_paise'])} "
                                     f"(delta {format_money(printed_paise - dept['computed_paise'])})."),
                            page=page_no, context=text,
                            details={"department": dept["name"], "section": dept["section"],
                                     "printed": printed,
                                     "computed": format_money(dept["computed_paise"]),
                                     "delta": format_money(printed_paise - dept["computed_paise"])}))
                state = "after_subtotal"
                # keep dept record open until next dept header / section end
                dept = dept  # noqa
                continue

            # New department header (ends with a 6-digit code in parens).
            # Guards: a row must be closed, and the name must be non-empty —
            # item continuation cells like "(274613 )" share this shape.
            m = _DEPT_RE.match(text.rstrip())
            if m and row is None and m.group("name").strip() and not _is_row_start(ws):
                close_row()
                if dept is not None:
                    close_dept("new department header")
                dept = {
                    "name": m.group("name").strip(),
                    "code": m.group("code"),
                    "section": section,
                    "pages": [page_no],
                    "items": [],
                    "printed_subtotals": [],
                    "printed_dept_total": None,
                    "computed_paise": 0,
                }
                departments.append(dept)
                since_subtotal = []
                group = ""
                expected_sl = 1
                state = "after_dept_header"
                continue

            # Row start
            if _is_row_start(ws):
                close_row()
                if dept is None:
                    # stray row without header — create anonymous dept to keep data
                    dept = {"name": "(unlabeled)", "code": "", "section": section,
                            "pages": [page_no], "items": [], "printed_subtotals": [],
                            "printed_dept_total": None, "computed_paise": 0}
                    departments.append(dept)
                row = _new_row(ws, page_no, text, expected_sl)
                try:
                    expected_sl = int(row["sl"]) + 1 if row["sl"] else expected_sl + 1
                except ValueError:
                    expected_sl += 1
                state = "row_open"
                continue

            # Date group header (single date word in the code area)
            if len(ws) <= 2 and DATE_GROUP_RE.match(ws[0]["text"]) and ws[0]["x0"] < 75:
                close_row()
                group = ws[0]["text"]
                state = "after_date"
                continue

            # Sub-group header line (only name-area words, row closed)
            if (row is None and ws and all(40 <= w["x0"] < 215 for w in ws)
                    and state in ("after_dept_header", "after_subtotal",
                                  "after_date", "after_group")):
                group = text
                state = "after_group"
                continue

            # Continuation of the open row (multi-line name / alias / etc.)
            if row is not None:
                _extend_row(row, ws, text)
                continue

            # anything else (column headers, legends, bed details…) ignored
    # end of document
    close_row()
    close_dept("end of document")
    return departments, warnings, {}


def _new_row(ws: list, page_no: int, text: str, expected_sl: int = 1) -> dict:
    row = {
        "page": page_no,
        "sl": "", "code": "", "name_parts": [], "alias_parts": [],
        "doctor_parts": [], "start_parts": [], "end_parts": [],
        "qty_parts": [], "tariff_parts": [], "dis_parts": [], "amount_parts": [],
        "raw_lines": [text],
    }
    _assign(row, ws)
    # Patient section renders SL and service code glued into one token
    # (e.g. "176085" = SL 1 + code 76085). Split using the expected SL.
    if row["sl"] and not row["code"] and "," not in row["sl"]:
        pref = str(expected_sl)
        if len(row["sl"]) > len(pref) and row["sl"].startswith(pref):
            row["code"] = row["sl"][len(pref):]
            row["sl"] = pref
    return row


def _extend_row(row: dict, ws: list, text: str):
    row["raw_lines"].append(text)
    _assign(row, ws)


def _assign(row: dict, ws: list):
    for w in ws:
        win = window_of(w["x0"])
        t = w["text"]
        if win == "sl" and not row["sl"] and re.fullmatch(r"[\d,]+", t):
            row["sl"] = t
        elif win == "code":
            if not row["code"] and t.isdigit():
                row["code"] = t
            else:
                # glued serial/name fragments on continuation lines
                row["name_parts"].append(t)
        elif win == "name":
            row["name_parts"].append(t)
        elif win == "alias":
            if row["alias_parts"] and row["alias_parts"][-1][0] == len(row["raw_lines"]) - 1:
                row["alias_parts"][-1][1].append(t)
            else:
                row["alias_parts"].append([len(row["raw_lines"]) - 1, [t]])
        elif win == "doctor":
            row["doctor_parts"].append(t)
        elif win == "start":
            row["start_parts"].append(t)
        elif win == "end":
            row["end_parts"].append(t)
        elif win == "qty":
            if QTY_RE.match(t):
                row["qty_parts"].append(t)
        elif win == "tariff":
            if is_money(t):
                row["tariff_parts"].append(t)
        elif win == "discount":
            if DISCOUNT_RE.match(t):
                row["dis_parts"].append(t)
        elif win == "amount":
            if is_money(t):
                row["amount_parts"].append(t)


def _finalize_row(row: dict) -> ExtractedItem:
    name_text = " ".join(row["name_parts"]).strip()
    item_name, hsn, pmis = _clean_name(name_text)
    qty_raw = " ".join(row["qty_parts"]).strip()
    qty, unit = _parse_qty(qty_raw)
    tariff_raw = " ".join(row["tariff_parts"]).strip()
    dis_raw = " ".join(row["dis_parts"]).strip()
    amount_raw = " ".join(row["amount_parts"]).strip()
    doctor = " ".join(row["doctor_parts"]).strip()
    start = " ".join(row["start_parts"]).strip()
    end = " ".join(row["end_parts"]).strip()
    alias_parts = [
        _normalize_alias(" ".join(words))
        for _, words in row["alias_parts"]
        if any(ch.isalnum() for ch in " ".join(words))   # drop stray brackets
    ]
    raw_text = "\n".join(row["raw_lines"])

    unit_rate = amount = None
    rate_paise = amt_paise = None
    try:
        if tariff_raw:
            unit_rate = str(parse_money(tariff_raw))
            rate_paise = int(parse_money(tariff_raw) * 100)
    except ValueError:
        unit_rate = None
    try:
        if amount_raw:
            amount = str(parse_money(amount_raw))
            amt_paise = int(parse_money(amount_raw) * 100)
    except ValueError:
        amount = None

    # Arithmetic check: amount == qty x tariff x (1 + dis/100), half-up.
    check = "no_check"
    if amt_paise is not None and rate_paise is not None and qty is not None and dis_raw:
        try:
            dis = Decimal(dis_raw.replace("%", ""))
            expected = (qty * Decimal(unit_rate) * (Decimal(1) + dis / Decimal(100))
                        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            expected_paise = int(expected * 100)
            if expected_paise == amt_paise:
                check = "amount_match"
            else:
                check = "amount_mismatch"
        except Exception:
            check = "no_check"

    # confidence / review
    problems = []
    if not item_name:
        problems.append("missing name")
    if amt_paise is None:
        problems.append("missing/unparseable amount")
    if check == "amount_mismatch":
        problems.append("amount arithmetic mismatch")
    if problems:
        confidence, review = "low", "review"
    elif check == "no_check":
        confidence, review = "medium", "ok"
    else:
        confidence, review = "high", "ok"

    # The doctor cell wraps as "Dr. X (" + "SPECIALITY )" — the speciality
    # lands in the name column on the continuation line. Rejoin when the
    # evidence shows the open parenthesis on the doctor side.
    if doctor.endswith("(") and item_name.endswith(")"):
        m = re.match(r"^(.*?)\s+(\S+)\s*\)$", item_name)
        if m:
            item_name = m.group(1)
            doctor = f"{doctor}{m.group(2)})"

    item = ExtractedItem(
        department="",  # filled by caller
        section="",
        sl_no=row["sl"],
        service_code=row["code"],
        description_raw=name_text,
        item_name=item_name,
        hsn=hsn,
        pmis_reference=pmis,
        alias_parts=alias_parts,
        doctor_raw=doctor,
        start_date_raw=start,
        end_date_raw=end,
        qty_raw=qty_raw,
        unit=unit,
        qty=str(qty) if qty is not None else None,
        unit_rate_raw=tariff_raw,
        unit_rate=unit_rate,
        discount_pct_raw=dis_raw,
        amount_raw=amount_raw,
        amount=amount,
        raw_text=raw_text,
        source_page=row["page"],
        confidence=confidence,
        review=review,
        check=check,
    )
    item.amount_paise = amt_paise  # transient, for subtotal math
    return item
