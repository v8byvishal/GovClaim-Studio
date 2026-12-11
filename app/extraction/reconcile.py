"""Reconciliation checks — warnings only, source amounts are never changed.

All arithmetic uses integer paise. Known, printed rounding artifacts
(e.g. page-1 sum vs printed Service Amount) are surfaced as explicit
warnings with exact values, never silently adjusted.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from ..money import parse_money, money_str, from_paise
from .models import ExtractedWarning

__all__ = ["reconcile"]


def add_paise(*amounts: int) -> int:
    """Exact sum of integer-paise amounts."""
    return sum(amounts)


def format_money(paise: int) -> str:
    """Format an integer-paise amount as a printed rupee string."""
    return money_str(from_paise(paise))


def _paise(value: Optional[str]) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(parse_money(value) * 100)
    except (ValueError, TypeError):
        return None


def _warn(code, message, page=None, context="", details=None, severity="warning"):
    return ExtractedWarning(code=code, message=message, page=page, context=context,
                            severity=severity, details=details or {})


def reconcile(page1_summary: list, departments: list, finance_fields: dict,
              section_totals: dict) -> tuple:
    """Cross-check every printed total against independently summed values.

    Returns (warnings, totals_dict).
    """
    warnings: list = []

    # --- department computed totals per section/name -------------------
    computed: dict = {}          # (section, name) -> paise
    for d in departments:
        computed[(d["section"], d["name"])] = d["computed_paise"]

    payer_sum = sum(v for (s, _), v in computed.items() if s == "payer")
    patient_sum = sum(v for (s, _), v in computed.items() if s == "patient_payable")

    # --- 1. page-1 summary vs (payer + patient) department sums -------
    page1_map = {r["name"]: r for r in page1_summary}
    dept_names = {name for (_, name) in computed}
    for name, row in page1_map.items():
        printed = _paise(row["amount_raw"])
        p = computed.get(("payer", name), 0)
        q = computed.get(("patient_payable", name), 0)
        if ("payer", name) not in computed and ("patient_payable", name) not in computed:
            warnings.append(_warn(
                "dept_missing_sections",
                f"Page-1 summary department '{name}' was not found in the itemised "
                f"sections.", page=1, context=f"{name} {row['amount_raw']}",
                details={"department": name}))
            continue
        total = add_paise(p, q)
        if printed is not None and total != printed:
            warnings.append(_warn(
                "page1_dept_mismatch",
                f"Page-1 summary vs itemised rows for '{name}': printed "
                f"{row['amount_raw']} vs computed {format_money(total)} "
                f"(delta {format_money(printed - total)}).",
                page=1, context=f"{name} {row['amount_raw']}",
                details={"department": name, "printed": row["amount_raw"],
                         "computed": format_money(total),
                         "delta": format_money(printed - total)}))
    for name in sorted(dept_names - set(page1_map)):
        warnings.append(_warn(
            "dept_missing_page1",
            f"Itemised department '{name}' has no page-1 summary row.",
            details={"department": name}))

    # --- 2. section sums vs printed section totals --------------------
    section_printed = {}
    for key in ("payer_payable_total", "patient_payable_total", "grand_total"):
        ev = section_totals.get(key)
        if ev and ev.value:
            section_printed[key] = ev

    if "payer_payable_total" in section_printed:
        printed = _paise(section_printed["payer_payable_total"].value)
        if printed != payer_sum:
            warnings.append(_warn(
                "payer_total_mismatch",
                f"Payer section: sum of department totals {format_money(payer_sum)} "
                f"vs printed Payer Payable Total "
                f"{section_printed['payer_payable_total'].value} "
                f"(delta {format_money(printed - payer_sum)}). "
                f"Likely printed rounding — not adjusted.",
                page=section_printed["payer_payable_total"].page,
                context=section_printed["payer_payable_total"].raw,
                details={"printed": section_printed["payer_payable_total"].value,
                         "computed": format_money(payer_sum),
                         "delta": format_money(printed - payer_sum)}))
    if "patient_payable_total" in section_printed:
        printed = _paise(section_printed["patient_payable_total"].value)
        if printed != patient_sum:
            warnings.append(_warn(
                "patient_total_mismatch",
                f"Patient section: sum of department totals {format_money(patient_sum)} "
                f"vs printed Patient Payable Total "
                f"{section_printed['patient_payable_total'].value} "
                f"(delta {format_money(printed - patient_sum)}). "
                f"Likely printed rounding — not adjusted.",
                page=section_printed["patient_payable_total"].page,
                context=section_printed["patient_payable_total"].raw,
                details={"printed": section_printed["patient_payable_total"].value,
                         "computed": format_money(patient_sum),
                         "delta": format_money(printed - patient_sum)}))

    grand = section_printed.get("grand_total")
    if grand and "payer_payable_total" in section_printed and "patient_payable_total" in section_printed:
        g = _paise(grand.value)
        p = _paise(section_printed["payer_payable_total"].value)
        q = _paise(section_printed["patient_payable_total"].value)
        if None not in (g, p, q) and add_paise(p, q) != g:
            warnings.append(_warn(
                "grand_total_mismatch",
                f"Grand Total {grand.value} != printed payer "
                f"{section_printed['payer_payable_total'].value} + patient "
                f"{section_printed['patient_payable_total'].value} "
                f"(delta {format_money(g - add_paise(p, q))}).",
                page=grand.page, context=grand.raw,
                details={"printed": grand.value,
                         "computed": format_money(add_paise(p, q)),
                         "delta": format_money(g - add_paise(p, q))}))

    # --- 3. page-1 sum vs printed Service Amount (rounding) -----------
    page1_sum = sum(_paise(r["amount_raw"]) or 0 for r in page1_summary)
    finance = {k: v for k, v in finance_fields.items()}
    svc = finance.get("service_amount")
    if svc and svc.value:
        printed = _paise(svc.value)
        if printed != page1_sum:
            warnings.append(_warn(
                "service_amount_rounding",
                f"Page-1 department sum {format_money(page1_sum)} vs printed "
                f"Service Amount {svc.value} "
                f"(delta {format_money(printed - page1_sum)}) — printed rounding; "
                f"values preserved as printed.",
                page=svc.page, context=svc.raw,
                details={"printed": svc.value,
                         "computed": format_money(page1_sum),
                         "delta": format_money(printed - page1_sum)}))

    # --- 4. page-2 internal consistency -------------------------------
    def cmp_field(code, a_key, b_key, msg):
        a, b = finance.get(a_key), finance.get(b_key)
        if a and b and a.value and b.value:
            pa, pb = _paise(a.value), _paise(b.value)
            if pa is not None and pb is not None and pa != pb:
                warnings.append(_warn(
                    code, msg.format(a=a_key, b=b_key, va=a.value, vb=b.value,
                                     delta=format_money(pa - pb)),
                    page=a.page, context=f"{a.raw} || {b.raw}",
                    details={"left": a.value, "right": b.value,
                             "delta": format_money(pa - pb)}))

    cmp_field("finance_field_mismatch", "service_amount", "total_payable_amount",
              "Service Amount ({va}) != Total Payable Amount ({vb}), delta {delta}.")
    cmp_field("finance_field_mismatch", "service_amount", "bill_of_supply",
              "Service Amount ({va}) != Bill of Supply amount ({vb}), delta {delta}.")
    if grand and svc and grand.value and svc.value:
        pg, ps = _paise(grand.value), _paise(svc.value)
        if pg is not None and ps is not None and pg != ps:
            warnings.append(_warn(
                "grand_vs_service_mismatch",
                f"Printed Grand Total {grand.value} vs Service Amount {svc.value} "
                f"(delta {format_money(pg - ps)}).",
                page=grand.page, context=grand.raw,
                details={"printed": grand.value, "service": svc.value,
                         "delta": format_money(pg - ps)}))

    # Authorization vs printed payer total; To Pay vs printed patient total
    auth = finance.get("authorization_amount")
    if auth and auth.value and "payer_payable_total" in section_printed:
        pa = _paise(auth.value)
        pp = _paise(section_printed["payer_payable_total"].value)
        if pa is not None and pp is not None and pa != pp:
            warnings.append(_warn(
                "authorization_vs_payer_mismatch",
                f"Authorization Amount {auth.value} vs printed Payer Payable Total "
                f"{section_printed['payer_payable_total'].value} "
                f"(delta {format_money(pa - pp)}) — never adjusted automatically.",
                page=auth.page, context=auth.raw,
                details={"authorization": auth.value,
                         "payer_payable_total":
                             section_printed["payer_payable_total"].value,
                         "delta": format_money(pa - pp)}))
    to_pay = finance.get("to_pay")
    if to_pay and to_pay.value and "patient_payable_total" in section_printed:
        pt = _paise(to_pay.value)
        pp = _paise(section_printed["patient_payable_total"].value)
        if pt is not None and pp is not None and pt != pp:
            warnings.append(_warn(
                "to_pay_vs_patient_mismatch",
                f"To Pay {to_pay.value} vs printed Patient Payable Total "
                f"{section_printed['patient_payable_total'].value} "
                f"(delta {format_money(pt - pp)}) — never adjusted automatically.",
                page=to_pay.page, context=to_pay.raw,
                details={"to_pay": to_pay.value,
                         "patient_payable_total":
                             section_printed["patient_payable_total"].value,
                         "delta": format_money(pt - pp)}))

    # Deposit vs To Pay + Refund
    dep = finance.get("deposit")
    refund = finance.get("refund")
    if dep and dep.value and to_pay and to_pay.value:
        pd_, pt = _paise(dep.value), _paise(to_pay.value)
        pr = _paise(refund.value) if refund and refund.value else 0
        if None not in (pd_, pt) and pd_ != add_paise(pt, pr):
            warnings.append(_warn(
                "deposit_to_pay_mismatch",
                f"Deposit {dep.value} != To Pay {to_pay.value} + Refund "
                f"{format_money(pr or 0)} "
                f"(delta {format_money(pd_ - add_paise(pt, pr or 0))}).",
                page=dep.page, context=dep.raw,
                details={"deposit": dep.value, "to_pay": to_pay.value,
                         "refund": (refund.value if refund else "0.00"),
                         "delta": format_money(pd_ - add_paise(pt, pr or 0))}))

    totals = {
        "page1_department_sum": format_money(page1_sum),
        "payer_section_sum": format_money(payer_sum),
        "patient_section_sum": format_money(patient_sum),
        "sections_sum": format_money(add_paise(payer_sum, patient_sum)),
        "printed_service_amount": svc.value if svc else None,
        "printed_payer_total": (section_printed["payer_payable_total"].value
                                if "payer_payable_total" in section_printed else None),
        "printed_patient_total": (section_printed["patient_payable_total"].value
                                  if "patient_payable_total" in section_printed else None),
        "printed_grand_total": grand.value if grand else None,
        "department_count_page1": len(page1_summary),
        "department_records": len(departments),
        "item_count": sum(len(d["items"]) for d in departments),
    }
    return warnings, totals
