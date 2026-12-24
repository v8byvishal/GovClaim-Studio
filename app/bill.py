"""Canonical Final Bill builder — backend Decimal engine for the Phase 2 UI.

Everything here uses the verified CGHS master catalogue (2,594 codes from
the three ward workbooks) and strict quantity validation. The browser never
computes a rate or multiplies rate × quantity: it submits codes, explicit
quantities and manual items, and receives exact paise-quantized figures.

Fixed leading section order in the Final Bill:
    1. ICU Charges (incl. HDU)
    2. Ward Charges
    3. Consultation Charges
    4. remaining rows in source order

Scheme-claimable, patient-payable and unclassified/pending amounts are
reported separately. Annexures are separate and never double-counted in
the claimable total.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional

from .catalogue import CGHSRateCatalogue
from .money import money_str, parse_money, quantize_paise, to_paise
from .qty import QuantityValidationError, parse_payable_qty
from .rates import calculate_procedure_rate

__all__ = ["build_final_bill", "section_rank", "ICU_CODES", "WARD_CODES",
           "CONSULTATION_CODES"]

ICU_CODES = {"CC001", "CC007"}
WARD_CODES = {"WC001"}
CONSULTATION_CODES = {"CN001", "CN002", "CN003", "CN004"}
_SECTION_TITLES = {
    0: "ICU Charges (incl. HDU)",
    1: "Ward Charges",
    2: "Consultation Charges",
    3: "Other Approved / Source Order",
}


def section_rank(code: str, description: str = "") -> int:
    """Deterministic Final Bill row ordering — no rate arithmetic."""
    c = str(code or "").strip().upper()
    if c in ICU_CODES:
        return 0
    if c in WARD_CODES:
        return 1
    if c in CONSULTATION_CODES or c.startswith("CN"):
        return 2
    return 3


def _dec(value: Any) -> Decimal:
    return quantize_paise(parse_money(str(value if value not in (None, "") else "0")))


def _paise(value: Any) -> int:
    return to_paise(_dec(value))


def build_final_bill(payload: dict, catalogue: CGHSRateCatalogue,
                     railway_catalogue=None) -> dict:
    """Build the authoritative Final Bill structure from a UI/claim payload.

    Raises ValueError on invalid scheme/ward or invalid quantity. Non-numeric
    master cells and unknown codes are reported as review rows with NO
    computed amount (never coerced). Rejected quantities are reported with
    ``status: quantity_invalid`` and ``calculated_amount: None``; they are
    excluded from every total.
    """
    if not isinstance(payload, dict):
        raise ValueError("body must be a JSON object")
    scheme = payload.get("scheme") or "cghs"
    if scheme not in ("cghs", "railway"):
        raise ValueError(f"unknown scheme: {scheme!r}")
    if scheme == "railway":
        return {
            "scheme": "railway",
            "status": "pending_catalogue",
            "rows": [], "annexures": [], "reconciliation": [],
            "totals": {
                "scheme_claimable": None, "patient_payable": None,
                "unclassified_pending": None, "bill_total": None,
            },
            "corrections": [], "warnings": [], "section_titles": _SECTION_TITLES,
            "note": ("Railway rate catalogue pending verification — "
                     "calculations are disabled; no CGHS fallback and no "
                     "portal data leakage."),
        }

    ward = str(payload.get("ward_category") or payload.get("ward") or "semi").strip().lower()
    if ward not in ("general", "semi", "private"):
        raise ValueError(f"unknown ward category: {ward!r}")

    code_rows = payload.get("code_rows") or []
    if not isinstance(code_rows, list):
        raise ValueError("code_rows must be a list")

    rows = []
    claimable_paise = patient_code_paise = 0
    # ``billed_amount`` stays on each row as the ORIGINAL hospital reference.
    # It is NEVER summed into scheme-claimable, patient-payable or bill
    # totals: an uncalculated/rejected row contributes zero to every total.
    for idx, raw in enumerate(code_rows):
        if not isinstance(raw, dict):
            raise ValueError(f"code row {idx + 1} must be an object")
        code = str(raw.get("code") or "").strip().upper()
        qty_raw = raw.get("qty")
        section = str(raw.get("section") or "payer")
        # Strict quantity validation happens FIRST, before any calculation.
        try:
            qty = parse_payable_qty(qty_raw)
        except QuantityValidationError as exc:
            rows.append({
                "index": idx, "code": code, "description": "",
                "qty": str(qty_raw if qty_raw is not None else ""),
                "section": section, "ward_rate": None,
                "calculated_amount": None, "billed_amount": str(raw.get("billed_amount") or ""),
                "difference": None, "status": "quantity_invalid",
                "section_rank": section_rank(code),
                "note": str(exc), "source": raw.get("source") or "",
            })
            continue
        try:
            rec = catalogue.get(code)
        except KeyError:
            rows.append({
                "index": idx, "code": code, "description": "",
                "qty": str(qty), "section": section,
                "ward_rate": None, "calculated_amount": None,
                "billed_amount": str(raw.get("billed_amount") or ""),
                "difference": None, "status": "rate_unavailable",
                "section_rank": section_rank(code),
                "note": ("Approved CGHS code not present in the 2,594-record "
                         "master catalogue — no rate assigned"),
                "source": raw.get("source") or "",
            })
            continue
        calc = calculate_procedure_rate(
            rec, ward=ward, category="Procedure", qty=qty,
            approved_mapping=True, billed_amount=raw.get("billed_amount"))
        row = {
            "index": idx, "code": code, "description": rec.description,
            "qty": str(qty), "section": section,
            "ward_rate": calc.get("ward_rate"),
            "calculated_amount": calc.get("calculated_amount"),
            "billed_amount": calc.get("billed_amount"),
            "difference": calc.get("difference"),
            "status": calc["status"],
            "section_rank": section_rank(code, rec.description),
            "ward_rate_column": calc.get("ward_rate_column"),
            "master_rate_raw": calc.get("master_rate_raw"),
            "master_rate_status": calc.get("master_rate_status"),
            "note": calc.get("note") or "",
            "source": raw.get("source") or "",
        }
        rows.append(row)
        if calc["status"] == "calculated":
            if section == "patient_payable":
                patient_code_paise += _paise(calc["calculated_amount"])
            else:
                claimable_paise += _paise(calc["calculated_amount"])

    # Fixed leading order, stable source order within each group.
    rows.sort(key=lambda r: (r["section_rank"], r["index"]))

    # Annexures / manual items are kept SEPARATE and never added to the
    # claimable total. Their amounts are displayed as patient-payable or
    # unclassified/pending depending on section.
    annexures = []
    patient_payable_paise = 0
    unclassified_paise = 0
    groups: dict = {}
    for raw in payload.get("manual_items") or []:
        if not isinstance(raw, dict):
            continue
        dept = str(raw.get("department") or "Manual / Annexure")
        groups.setdefault(dept, []).append(raw)
    for dept, items in groups.items():
        rendered = []
        dept_paise = 0
        for it in items:
            qty_raw = it.get("qty")
            try:
                qty = parse_payable_qty(qty_raw)
            except QuantityValidationError as exc:
                rendered.append({
                    "name": str(it.get("name") or ""), "qty": str(qty_raw if qty_raw is not None else ""),
                    "rate": str(it.get("rate") or ""), "amount": None,
                    "status": "quantity_invalid", "note": str(exc),
                })
                continue
            rate_raw = it.get("rate")
            if rate_raw not in (None, ""):
                try:
                    rate = _dec(rate_raw)
                except Exception:
                    rendered.append({
                        "name": str(it.get("name") or ""), "qty": str(qty),
                        "rate": str(rate_raw), "amount": None,
                        "status": "rate_review_required",
                        "note": "manual annexure rate is non-numeric — no amount computed",
                    })
                    continue
                amt = quantize_paise(rate * qty)
                amount = money_str(amt)
                dept_paise += to_paise(amt)
                if str(it.get("section") or "patient_payable") == "patient_payable":
                    patient_payable_paise += to_paise(amt)
                else:
                    unclassified_paise += to_paise(amt)
            else:
                amount = None
            rendered.append({
                "name": str(it.get("name") or ""), "qty": str(qty),
                "rate": money_str(rate) if rate_raw not in (None, "") else None,
                "amount": amount, "status": "listed",
                "note": str(it.get("note") or ""),
            })
        annexures.append({"department": dept, "items": rendered,
                          "total": money_str(Decimal(dept_paise) / 100)})

    # Hospital summary reconciliation (if supplied from PDF extraction).
    reconciliation = []
    for r in payload.get("reconciliation") or []:
        if not isinstance(r, dict):
            continue
        printed = r.get("printed")
        computed = r.get("computed")
        diff = None
        if printed not in (None, "") and computed not in (None, ""):
            try:
                diff = money_str(Decimal(_paise(printed) - _paise(computed)) / 100)
            except Exception:
                diff = None
        reconciliation.append({
            "department": str(r.get("department") or ""),
            "printed": str(printed) if printed not in (None, "") else None,
            "computed": str(computed) if computed not in (None, "") else None,
            "difference": diff,
            "match": diff == "0.00" if diff is not None else None,
        })

    return {
        "scheme": "cghs",
        "ward": ward,
        "rows": rows,
        "annexures": annexures,
        "reconciliation": reconciliation,
        "corrections": payload.get("corrections") or [],
        "totals": {
            "scheme_claimable": money_str(Decimal(claimable_paise) / 100),
            "patient_payable": money_str(
                Decimal(patient_payable_paise + patient_code_paise) / 100),
            "unclassified_pending": money_str(Decimal(unclassified_paise) / 100),
            "bill_total": money_str(Decimal(
                claimable_paise + patient_payable_paise +
                unclassified_paise + patient_code_paise) / 100),
        },
        "section_titles": _SECTION_TITLES,
        "catalogue_count": len(catalogue),
        "note": ("Exact selected-ward CGHS master workbook rate × explicitly "
                 "entered quantity, computed server-side with Decimal "
                 "arithmetic. No automatic quantity, no half-day split, no "
                 "multipliers, no JS rate calculator."),
    }
