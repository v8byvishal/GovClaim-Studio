"""Phase 9.6 — Standard Government Bill assembly (Sections 1–5, H).

One consistent internal government-standard bill regardless of the
source hospital layout:

  Section A — Patient and admission details (ONLY the 11 primary fields)
  Section B — Hospital and bill information (hospital, original bill
              number, bill date — kept separate from each other)
  Section C — Department-wise bill breakup (every department + original
              line items, page evidence kept)
  Section D — Financial summary (printed originals, department totals,
              deposits, payer/patient split, net payable + an
              independent reconciliation block that records — never
              fixes — discrepancies)
  Section E — Manual corrections audit (original vs corrected, user,
              reason, timestamp, source evidence; reversible entries
              marked; originals never overwritten)

All money flows through integer-paise arithmetic (app.money). The
output is explicitly marked internal / not an official submission
template (no verified official source exists).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from .extraction.schema import PRIMARY_FIELDS, PRIMARY_LABELS
from .money import (add_paise, from_paise, money_str, parse_money,
                    to_paise)

__all__ = ["STANDARD_BILL_LABEL", "STANDARD_BILL_NOTICE",
           "build_standard_bill", "primary_fields_for_claim"]

STANDARD_BILL_LABEL = "STANDARD GOVERNMENT HOSPITAL BILL"
STANDARD_BILL_NOTICE = (
    "Internal standardized bill generated from the hospital source PDF — "
    "NOT an official CGHS or Railway submission template (no verified "
    "official template source is available).")

# UI input-id / common aliases -> canonical primary field key
_FIELD_ALIASES = {
    "patientName": "patient_name", "patient_name": "patient_name",
    "age": "age", "age_raw": "age", "patientAge": "age",
    "sex": "sex", "patientSex": "sex",
    "billNumber": "bill_number", "bill_number": "bill_number",
    "bpl": "bpl", "bplStatus": "bpl", "bpl_status": "bpl",
    "ipNumber": "ip_number", "ip_number": "ip_number",
    "uhid": "uhid",
    "doctor": "doctor", "treatingDoctor": "doctor",
    "doa": "doa", "admission_datetime": "doa", "doa_raw": "doa",
    "dod": "dod", "discharge_datetime": "dod", "dod_raw": "dod",
    "billDate": "bill_date", "bill_date": "bill_date",
    "bill_date_raw": "bill_date",
}

# Fallback: manual claims without an extraction snapshot — derive the
# 11 fields straight from the claim's patient/bill values (blank when
# never entered; never fabricated).
_CLAIM_SOURCES = {
    "patient_name": ("patient", "patient_name"),
    "age": ("patient", "age_raw"),
    "sex": ("patient", "sex"),
    "bpl": ("patient", "bpl"),
    "ip_number": ("patient", "ip_number"),
    "uhid": ("patient", "uhid"),
    "doctor": ("patient", "doctor"),
    "doa": ("patient", "doa_raw"),
    "dod": ("patient", "dod_raw"),
    "bill_number": ("bill", "bill_number"),
    "bill_date": ("bill", "bill_date_raw"),
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _field_record(value: str = "", *, page=None, confidence: str = "high",
                  review: bool = False, method: str = "claim",
                  note: str = "", raw: str = "", parts: Optional[dict] = None
                  ) -> dict:
    raw = raw or (value or "")
    return {
        "value": value or None,
        "raw": raw,
        "page": page,
        "confidence": confidence,
        "review": review,
        "method": method,
        "note": note,
        "parts": dict(parts or {}),
        "corrected": False,
        "original_value": None,
    }


def _patient_corrections(claim: dict) -> list:
    """Correction entries that target one of the 11 primary fields."""
    out = []
    for c in claim.get("corrections") or []:
        if not isinstance(c, dict):
            continue
        key = _FIELD_ALIASES.get(str(c.get("field", "")))
        if key in PRIMARY_FIELDS:
            entry = dict(c)
            entry["_canonical"] = key
            out.append(entry)
    return out


def primary_fields_for_claim(claim: dict) -> dict:
    """Effective Section A records for a saved claim.

    Originals come from the extraction snapshot (preferred) or the
    claim's own patient/bill values. Corrections NEVER overwrite the
    original — they produce an effective value with ``corrected=True``
    and the original kept in ``original_value`` / Section E.
    """
    extraction = claim.get("extraction") or {}
    primary_src = extraction.get("primary") or {}
    patient = claim.get("patient") or {}
    bill = claim.get("bill") or {}

    records: dict = {}
    for key in PRIMARY_FIELDS:
        rec = primary_src.get(key)
        if isinstance(rec, dict) and (rec.get("value") or rec.get("raw")):
            records[key] = _field_record(
                rec.get("value") or "", page=rec.get("page"),
                confidence=rec.get("confidence") or "high",
                review=bool(rec.get("review")),
                method=rec.get("method") or "extraction",
                note=rec.get("note") or "", raw=rec.get("raw") or "",
                parts=rec.get("parts") or {})
        else:
            group, src = _CLAIM_SOURCES[key]
            source = patient if group == "patient" else bill
            val = str(source.get(src) or "")
            records[key] = _field_record(
                val, method="claim" if val else "missing",
                note="" if val else
                "not provided — left blank (never fabricated)",
                review=not bool(val))

    # apply approved patient corrections (effective value, original kept)
    for c in _patient_corrections(claim):
        if c.get("reversed"):
            continue
        key = c["_canonical"]
        rec = records.get(key)
        if rec is None:
            continue
        new_val = str(c.get("value", ""))
        if not new_val and c.get("clear") is not True:
            continue
        if rec["value"] is None and not rec.get("original_value"):
            rec["original_value"] = None
        elif not rec.get("corrected"):
            rec["original_value"] = rec["value"]
        rec["value"] = new_val or None
        rec["corrected"] = True
        rec["method"] = "corrected"
    return {k: records[k] for k in PRIMARY_FIELDS}


def _section_b(claim: dict) -> dict:
    extraction = claim.get("extraction") or {}
    fmt = extraction.get("format") or {}
    hospital = (fmt.get("hospital") or {}).get("value") or \
        (claim.get("bill") or {}).get("hospital_footer") or ""
    bill = claim.get("bill") or {}
    prim = primary_fields_for_claim(claim)
    return {
        "hospital_name": hospital,
        "original_bill_number": (prim["bill_number"]["value"] or ""),
        "bill_date": (prim["bill_date"]["value"] or ""),
        "bill_date_note": prim["bill_date"]["note"],
        "source_file": (extraction.get("source") or {}).get("filename", ""),
        "source_sha256": (extraction.get("source") or {}).get("sha256", ""),
        "source_pages": (extraction.get("source") or {}).get("pages"),
    }


def _claim_line_items(claim: dict) -> list:
    """Working line items; fall back to the extraction snapshot when the
    claim was saved without line items (nothing is dropped)."""
    items = claim.get("line_items") or []
    if items:
        return items
    extraction = claim.get("extraction") or {}
    out = []
    for dept in extraction.get("departments") or []:
        for it in dept.get("items") or []:
            row = dict(it)
            row.setdefault("department", dept.get("name", ""))
            out.append(row)
    return out


def _section_c(claim: dict) -> list:
    """Departments in source order with their original line items."""
    items = _claim_line_items(claim)
    order: list = []
    groups: dict = {}
    for it in items:
        name = str(it.get("department") or "Unassigned")
        if name not in groups:
            groups[name] = []
            order.append(name)
        groups[name].append(it)
    # include extraction-only departments (empty working set still shows)
    extraction = claim.get("extraction") or {}
    for dept in extraction.get("departments") or []:
        n = dept.get("name")
        if n and n not in groups:
            groups[n] = []
            order.append(n)
    return [{"department": n, "items": groups[n]} for n in order]


def _paise(value) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        if isinstance(value, str):
            value = parse_money(value)
        return to_paise(value)
    except (ValueError, TypeError):
        return None


def _money(value: Optional[int]) -> Optional[str]:
    return money_str(from_paise(value)) if value is not None else None


def _section_d(claim: dict) -> dict:
    """Financial summary + independent reconciliation (never adjusted)."""
    finance = claim.get("finance") or {}
    extraction = claim.get("extraction") or {}
    recon = claim.get("reconciliation") or {}

    # department totals computed from line items (paise-exact)
    dept_totals: list = []
    computed_total = 0
    computed_any = False
    for group in _section_c(claim):
        paise = 0
        any_row = False
        for it in group["items"]:
            p = _paise(it.get("amount"))
            if p is None:
                # amounts stored as Decimal -> str via to_dict already
                p = _paise(str(it.get("amount") or "") or None)
            if p is not None:
                paise += p
                any_row = True
        if any_row:
            computed_total += paise
            computed_any = True
        dept_totals.append({"department": group["department"],
                            "computed_total": _money(paise) if any_row else None})

    # printed financial summary values (originals, verbatim-parsed)
    printed = {
        "service_amount": _money(_paise(str(finance.get("service_amount") or "") or None)),
        "department_total_printed": _money(
            _paise(str(finance.get("exact_department_sum") or "") or None)),
        "deposit_cash": _money(_paise(str(finance.get("deposit_cash") or "") or None)),
        "deposit_non_cash": _money(_paise(str(finance.get("deposit_non_cash") or "") or None)),
        "deposit_total": _money(_paise(str(finance.get("deposit_total") or "") or None)),
        "to_pay_cash": _money(_paise(str(finance.get("to_pay_cash") or "") or None)),
        "to_pay_non_cash": _money(_paise(str(finance.get("to_pay_non_cash") or "") or None)),
        "to_pay_total": _money(_paise(str(finance.get("to_pay_total") or "") or None)),
        "net_payable": _money(_paise(str(finance.get("net_payable") or "") or None)),
        "total_payable": _money(_paise(str(finance.get("total_payable") or "") or None)),
    }

    # payer/patient split: reconciliation result first, then the printed
    # section totals from the source bill (originals — never invented).
    totals = extraction.get("totals") or {}
    patient_payable = _money(
        _paise(str(recon.get("patient_payable") or "") or None)) \
        or totals.get("printed_patient_total") or None
    payer_payable = _money(
        _paise(str(recon.get("payer_payable") or "") or None)) \
        or totals.get("printed_payer_total") or None
    printed["printed_grand_total"] = totals.get("printed_grand_total") or None
    printed["payer_section_sum"] = totals.get("payer_section_sum") or None
    printed["patient_section_sum"] = totals.get("patient_section_sum") or None

    # independent reconciliation: computed lines vs printed totals
    discrepancies: list = []
    printed_dept = _paise(str(finance.get("exact_department_sum") or "") or None)
    if computed_any and printed_dept is not None and computed_total != printed_dept:
        discrepancies.append({
            "code": "lines_vs_printed_department_total",
            "computed": _money(computed_total),
            "printed": _money(printed_dept),
            "difference": _money(computed_total - printed_dept),
            "detail": "Sum of line items differs from the printed department "
                      "total — recorded only; source values never adjusted.",
        })
    for d in finance.get("discrepancies") or []:
        discrepancies.append({
            "code": d.get("field") or "printed_discrepancy",
            "computed": d.get("printed_b") or "",
            "printed": d.get("printed_a") or "",
            "difference": "",
            "detail": d.get("detail") or "",
        })

    return {
        "printed": printed,
        "department_totals": dept_totals,
        "computed_lines_total": _money(computed_total) if computed_any else None,
        "patient_payable": patient_payable,
        "payer_payable": payer_payable,
        "discrepancies": discrepancies,
        "amount_in_words": finance.get("amount_in_words") or "",
        "reconciliation_status": recon.get("status") or "",
        "note": "All values are the hospital's printed originals or "
                "paise-exact sums of printed line items. Discrepancies are "
                "recorded — never adjusted to force a match.",
    }


def _section_e(claim: dict) -> list:
    """Manual-correction audit trail (originals preserved)."""
    rows: list = []
    for c in claim.get("corrections") or []:
        if not isinstance(c, dict):
            continue
        key = _FIELD_ALIASES.get(str(c.get("field", "")))
        rows.append({
            "kind": "patient_field" if key in PRIMARY_FIELDS else "field",
            "field": c.get("field", ""),
            "original": c.get("original", ""),
            "corrected": c.get("value", ""),
            "reason": c.get("reason", ""),
            "user": c.get("user", ""),
            "at": c.get("at") or c.get("timestamp", ""),
            "evidence": c.get("evidence", ""),
            "reversed": bool(c.get("reversed")),
            "source": "claim.corrections",
        })
    for c in claim.get("railway_corrections") or []:
        if not isinstance(c, dict):
            continue
        changes = c.get("changes") or {}
        parts = "; ".join(
            f"{f}: {ch.get('original')!r} → {ch.get('new')!r}"
            for f, ch in changes.items() if isinstance(ch, dict))
        rows.append({
            "kind": "item",
            "field": f"row sl={c.get('sl_no', '')}",
            "original": parts,
            "corrected": parts,
            "reason": c.get("reason", ""),
            "user": c.get("user", ""),
            "at": c.get("at", ""),
            "evidence": "extraction snapshot retained",
            "reversed": False,
            "source": "railway_corrections",
        })
    for v in claim.get("railway_voids") or []:
        if not isinstance(v, dict):
            continue
        rows.append({
            "kind": "void",
            "field": f"row sl={v.get('sl_no', '')}",
            "original": f"{v.get('item_name', '')} {v.get('original_amount', '')}",
            "corrected": "voided (row kept as evidence)",
            "reason": v.get("reason", ""),
            "user": v.get("user", ""),
            "at": v.get("at", ""),
            "evidence": "row retained in extraction",
            "reversed": False,
            "source": "railway_voids",
        })
    for m in claim.get("railway_manual_items") or []:
        if not isinstance(m, dict):
            continue
        rows.append({
            "kind": "manual_item",
            "field": str(m.get("code", "")),
            "original": "(not in source bill)",
            "corrected": f"{m.get('description', '')} @ {m.get('rate', '')} "
                         f"= {m.get('amount', '')}",
            "reason": m.get("reason", ""),
            "user": m.get("user", ""),
            "at": m.get("at", ""),
            "evidence": "explicit manual entry — rate never invented",
            "reversed": m.get("approval") == "rejected",
            "source": "railway_manual_items",
        })
    return rows


def build_standard_bill(claim: dict) -> dict:
    """Assemble the full Standard Government Bill document (Sections A–E)."""
    prim = primary_fields_for_claim(claim)
    section_a = [
        {"key": k, "label": PRIMARY_LABELS[k], **prim[k]}
        for k in PRIMARY_FIELDS
    ]
    warnings: list = []
    missing = [r["label"] for r in section_a if not r["value"]]
    if missing:
        warnings.append({
            "code": "missing_primary_fields",
            "message": "Not printed on the source (left blank, never "
                       "fabricated): " + ", ".join(missing),
        })
    return {
        "label": STANDARD_BILL_LABEL,
        "official_format": False,
        "notice": STANDARD_BILL_NOTICE,
        "claim_id": claim.get("claim_id", ""),
        "scheme": claim.get("scheme", ""),
        "generated_at": _now(),
        "section_a": section_a,
        "section_b": _section_b(claim),
        "section_c": _section_c(claim),
        "section_d": _section_d(claim),
        "section_e": _section_e(claim),
        "warnings": warnings,
    }
