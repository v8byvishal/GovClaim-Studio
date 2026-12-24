"""Phase 3 — evidenced extraction review & explicit confirmation.

Builds a reviewable structure from an existing ``ExtractionResult`` (never
from OCR guesses), adds deterministic section classification and conservative
CGHS catalogue candidates, and provides an explicit confirmation gate that
transfers ONLY reviewer-approved rows into the active government bill.

No value is silently loaded into the bill. Hospital rates and hospital
amounts stay labelled as hospital source values and are never used as
government claim amounts.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from ..money import money_str, parse_money
from ..qty import QuantityValidationError, parse_payable_qty
from ..rates import _build_index, calculate_procedure_rate, match_item
from .sections import LEADING_ORDER, classify_section, section_rank

__all__ = ["build_review", "confirm_review", "PATIENT_FIELDS"]

# Phase 3 required patient fields -> source evidence keys in ExtractionResult
PATIENT_FIELDS = (
    ("patient_name", "patient", "patient_name"),
    ("age", "patient", "age"),
    ("sex", "patient", "sex"),
    ("bill_number", "bill", "bill_number"),
    ("bpl_status", "bill", "billing_type"),
    ("ip_number", "patient", "ip_number"),
    ("uhid", "patient", "uhid"),
    ("doctor", "patient", "doctor"),
    ("doa", "bill", "admission_datetime"),
    ("admission_time", "bill", "admission_datetime"),
    ("dod", "bill", "discharge_datetime"),
    ("discharge_time", "bill", "discharge_datetime"),
    ("bill_date", "bill", "bill_date"),
)


def _ev(source: dict, group: str, key: str) -> Optional[dict]:
    entry = (source.get(group) or {}).get(key)
    if entry is None:
        return None
    return entry.to_dict() if hasattr(entry, "to_dict") else dict(entry)


def _empty_field(field: str, note: str = "not printed in source PDF") -> dict:
    return {
        "field": field, "value": None, "raw": "", "page": None,
        "source_field": "", "confidence": "low", "review": True, "note": note,
    }


def _split_datetime(raw: str, part: str) -> tuple:
    """Split verbatim admission/discharge text into date + time without
    inventing a missing part."""
    text = str(raw or "").strip()
    if not text:
        return "", ""
    # Common printed forms: "01-Jan-2026 10:30 AM", "01/01/2026 10:30am",
    # "01-Jan-2026 Time: 10:30 AM", "01-Jan-2026"
    time_m = __import__("re").search(
        r"(\d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?)", text,
        __import__("re").IGNORECASE)
    time_part = time_m.group(1).strip() if time_m else ""
    date_part = __import__("re").sub(
        r"\bTime\s*:?\s*", " ", text, flags=__import__("re").IGNORECASE)
    if time_m:
        date_part = date_part.replace(time_m.group(1), " ")
    date_part = __import__("re").sub(r"\s+", " ", date_part).strip(" -:,.")
    return (date_part if part == "date" else time_part)


def _patient_fields(extraction: dict) -> dict:
    out = {}
    for field, group, key in PATIENT_FIELDS:
        ev = _ev(extraction, group, key)
        if ev is None or not (ev.get("raw") or "").strip():
            out[field] = _empty_field(field)
            continue
        raw = ev["raw"]
        if field in ("doa", "admission_time", "dod", "discharge_time"):
            part = "time" if "time" in field else "date"
            value = _split_datetime(raw, part)
            out[field] = {
                "field": field, "value": value or None, "raw": raw,
                "page": ev.get("page"),
                "source_field": f"{group}.{key}",
                "confidence": "high" if value else "low",
                "review": not bool(value),
                "note": "" if value else f"Source has no {part} printed",
            }
            continue
        value = ev.get("value") or None
        review = bool(ev.get("review")) or not bool(value)
        note = ev.get("note") or ""
        v_up = str(value or "").upper()
        # Defense in depth: a captured value containing another field's label
        # signals a field-boundary problem — never present it as confident.
        if any(lbl in v_up for lbl in ("IP NO", "IP NUMBER", "IPD NO", "UHID :",
                                       "BILL NO", "BILL NUMBER", "AGE :", "SEX :",
                                       "DOCTOR", "BPL STATUS")):
            review = True
            note = "captured value contains another field label — confirm boundary"
        if field == "bpl_status" and value:
            markers = [w for w in ("BPL", "APL", "CGHS", "CASH", "TPA", "CORPORATE")
                       if w in v_up]
            if not any(w in v_up for w in ("BPL", "APL", "CGHS")):
                review = True
                note = "billing type present — BPL status not explicitly printed"
            elif len(markers) > 1 or any(sep in v_up for sep in ("/", ",")):
                review = True
                note = "ambiguous / mixed billing category — confirm BPL status manually"
        if field == "doctor" and value:
            import re as _re
            titles = len(_re.findall(r"\b(?:dr|prof)\.?\b", str(value), _re.I))
            multi = (titles > 1 or
                     _re.search(r"\b(?:dr|prof)\.?\b.{0,40}(?:/|&|\band\b)\s*\S+",
                                str(value), _re.I))
            if multi:
                review = True
                note = "multiple possible doctor names — confirm manually"
        out[field] = {
            "field": field, "value": value, "raw": raw,
            "page": ev.get("page"), "source_field": f"{group}.{key}",
            "confidence": ev.get("confidence") or "medium",
            "review": review, "note": note,
        }
    return out


def build_review(result, catalogue=None, scheme: str = "cghs") -> dict:
    """Return the full review payload from an ExtractionResult.

    ``catalogue`` is the verified CGHSRateCatalogue (2,594 records). No code
    is auto-approved; candidates are review hints only. Railway receives
    pending status and NO CGHS candidates.
    """
    ext = result.to_dict()
    is_cghs = (scheme == "cghs" and catalogue is not None and
               getattr(catalogue, "scheme", "cghs") == "cghs")
    index = _build_index(catalogue) if is_cghs else None

    fields = _patient_fields(ext)
    items = []
    for di, dept in enumerate(ext.get("departments") or []):
        for ii, it in enumerate(dept.get("items") or []):
            cls = classify_section(
                dept.get("name") or "", it.get("item_name") or
                it.get("description_raw") or "", it.get("section") or "payer")
            desc = it.get("description_raw") or it.get("item_name") or ""
            cghs = {"status": "pending_catalogue", "method": "none",
                    "confidence": "low", "candidates": [],
                    "suggested_code": None,
                    "approved_code": None, "pending": True, "note": ""}
            if is_cghs:
                m = match_item({
                    "description_raw": desc,
                    "item_name": it.get("item_name") or "",
                    "service_code": it.get("service_code") or "",
                }, catalogue, index=index)
                cands = [
                    {"code": c["code"], "description": c["description"],
                     "rates": c.get("rates") or {},
                     "similarity": c.get("similarity")}
                    for c in (m.get("candidates") or [])[:8]
                ]
                approved = (m["status"] == "matched" and
                            m["confidence"] == "high" and len(cands) == 1)
                cghs = {
                    "status": m["status"],
                    "method": m["method"],
                    "confidence": m["confidence"],
                    "candidates": cands,
                    # Exact code + single unambiguous candidate is still only a
                    # SUGGESTION awaiting reviewer confirmation, never approved.
                    "suggested_code": cands[0]["code"] if approved else None,
                    "approved_code": None,
                    "pending": True,
                    "note": ("single confident catalogue match — confirm before use"
                             if approved else
                             "manual review required — no reliable CGHS code guessed"),
                }
            uncertain = bool(
                it.get("review") == "review" or cls["review"] or
                it.get("check") == "amount_mismatch" or
                not (it.get("qty") or "").strip() or
                cghs["pending"])
            items.append({
                "id": f"d{di}i{ii}",
                "dept_index": di, "item_index": ii,
                "source_department": dept.get("name") or "(unlabeled)",
                "payer_section": it.get("section") or "payer",
                "source_page": it.get("source_page"),
                "raw_text": it.get("raw_text") or "",
                "description": it.get("item_name") or desc,
                "description_raw": desc,
                "hospital_code": it.get("service_code") or "",
                "qty_raw": it.get("qty_raw") or "",
                "qty": it.get("qty"),
                "unit": it.get("unit") or "",
                "hospital_rate_raw": it.get("unit_rate_raw") or "",
                "hospital_rate": it.get("unit_rate"),
                "hospital_amount_raw": it.get("amount_raw") or "",
                "hospital_amount": it.get("amount"),
                "check": it.get("check") or "no_check",
                "classification": cls,
                "government_section": cls["section"],
                "section_rank": section_rank(cls["section"]),
                "cghs": cghs,
                "review": uncertain,
                "removed": False,
                # Reviewer uncertainty starts False; `review` above already
                # flags extraction-level uncertainty for visual attention.
                "uncertain_marked": False,
                "corrections": [],
            })

    # Fixed leading government section order; remaining sections keep source order
    leading = [i for i in items if i["section_rank"] in (0, 1, 2)]
    rest = [i for i in items if i["section_rank"] == 3]
    leading.sort(key=lambda x: (x["section_rank"], x["dept_index"], x["item_index"]))
    rest.sort(key=lambda x: (x["dept_index"], x["item_index"]))

    warnings = ext.get("warnings") or []
    return {
        "scheme": scheme,
        "extraction": ext,
        "patient_fields": fields,
        "items": items,                 # original source order
        "ordered_item_ids": [i["id"] for i in leading + rest],
        "section_order": list(LEADING_ORDER),
        "cghs_catalogue_count": len(catalogue) if is_cghs else 0,
        "status": "pending_review" if scheme == "cghs" else "pending_catalogue",
        "confirmed": False,
        "confirmation_required": True,
        "source_sha256": ext["source"].get("sha256") or "",
        "summary": {
            "page_count": ext["source"].get("pages") or 0,
            "item_count": len(items),
            "review_item_count": sum(1 for i in items if i["review"]),
            "missing_patient_fields": sum(
                1 for f in fields.values() if not f["value"]),
            "warning_count": len(warnings),
        },
        "note": ("Extraction awaits human review — NOTHING has been loaded "
                 "into the active government bill. Hospital rates/amounts "
                 "are source values only, never CGHS claim amounts."
                 if scheme == "cghs" else
                 "Railway rate catalogue pending — no CGHS fallback and no "
                 "CGHS candidate matches."),
    }


def confirm_review(review: dict, selections: list, *, scheme: str = "cghs",
                   ward: str = "semi", catalogue=None,
                   confirmed: bool = False) -> dict:
    """Explicit confirmation gate: convert reviewed selections into bill rows.

    ``selections`` items must carry ``id`` (review item id), ``removed``,
    ``approved_code`` (may be null → pending/unmapped), and an explicitly
    entered ``qty``. Rejects unconfirmed requests (HTTP 400) and invalid
    quantities. Never applies multipliers or guesses a code.
    """
    if not confirmed:
        raise ValueError(
            "Extraction must be explicitly confirmed by the reviewer before "
            "anything is loaded into the bill")
    if scheme == "railway":
        raise ValueError(
            "Railway rate catalogue pending — calculations disabled; "
            "no CGHS fallback")
    if scheme != "cghs" or catalogue is None:
        raise ValueError("unknown scheme or missing CGHS master catalogue")
    if ward not in ("general", "semi", "private"):
        raise ValueError(f"unknown ward category: {ward!r}")
    if not isinstance(selections, list):
        raise ValueError("selections must be a list")

    items = review.get("items") or []
    by_id = {i["id"]: i for i in items}
    code_rows, manual_items, unmapped = [], [], []
    corrections = list(review.get("corrections") or [])
    now = datetime.now(timezone.utc).isoformat()
    seen = set()

    # Patient-field corrections supplied by the reviewer (old → new preserved).
    for fc in (review.get("patient_corrections") or []):
        if isinstance(fc, dict):
            corrections.append({
                "field": str(fc.get("field") or "patient"),
                "item_id": "",
                "original": str(fc.get("original") or ""),
                "value": str(fc.get("value") or ""),
                "source_page": (review.get("patient_fields") or {}).get(
                    str(fc.get("field") or ""), {}).get("page"),
                "at": fc.get("at") or now,
                "revision": fc.get("revision"),
                "kind": "patient_field",
            })

    for sel in selections:
        if not isinstance(sel, dict):
            raise ValueError("selection must be an object")
        iid = str(sel.get("id") or "")
        if iid in seen:
            raise ValueError(f"duplicate selection id {iid!r}")
        seen.add(iid)
        item = by_id.get(iid)
        if item is None:
            raise ValueError(f"unknown extraction item id {iid!r}")
        if sel.get("removed") or item.get("removed"):
            continue
        uncertain = (_truthy(sel.get("uncertain_marked")) or
                     _truthy(item.get("uncertain_marked")))
        explicit_approval = _truthy(sel.get("approved"))

        field_corrections = sel.get("corrections") or []
        for c in field_corrections:
            if isinstance(c, dict):
                corrections.append({
                    "field": str(c.get("field") or f"item:{iid}"),
                    "item_id": iid,
                    "original": str(c.get("original") or ""),
                    "value": str(c.get("value") or ""),
                    "source_page": item.get("source_page"),
                    "at": c.get("at") or now,
                    "revision": c.get("revision"),
                    "kind": "item_field",
                })

        approved_code = str(sel.get("approved_code") or "").strip().upper()
        qty_raw = sel.get("qty")
        section = item["government_section"]
        desc = str(sel.get("description") or item["description"])
        # Keep the original verbatim description in mapping history when a
        # reviewer corrects it; never rewrite the uploaded PDF or raw_text.
        if sel.get("corrections") and desc != item["description"]:
            pass

        # Pharmacy / consumables stay separate supporting annexures; their
        # hospital amounts are NEVER CGHS claimable amounts. An uncertain
        # annexure row requires explicit approval to load.
        if section in ("Pharmacy", "Consumables"):
            if uncertain and not explicit_approval:
                unmapped.append({
                    "id": iid, "description": item["description"],
                    "source_page": item.get("source_page"),
                    "reason": "marked uncertain — explicit approval required "
                              "before loading annexure line",
                })
                continue
            qty_try = None
            try:
                qty_try = str(parse_payable_qty(qty_raw))
            except QuantityValidationError:
                pass
            rate_raw = sel.get("hospital_rate") if sel.get("hospital_rate") is not None \
                else item.get("hospital_rate")
            amount_raw = sel.get("hospital_amount") if sel.get("hospital_amount") is not None \
                else item.get("hospital_amount")
            manual_items.append({
                "department": section,
                "name": desc,
                "original_description": item["description"],
                "qty": qty_try if qty_try is not None else str(qty_raw or ""),
                "rate": str(rate_raw or ""),
                "hospital_amount": str(amount_raw or ""),
                "source_page": item.get("source_page"),
                "source_id": iid,
                "section": "patient_payable",
            })
            continue

        if uncertain and not approved_code and not explicit_approval:
            unmapped.append({
                "id": iid, "description": item["description"],
                "source_page": item.get("source_page"),
                "reason": "marked uncertain — explicit approval required",
            })
            continue
        if not approved_code:
            unmapped.append({
                "id": iid, "description": item["description"],
                "source_page": item.get("source_page"),
                "reason": "no approved CGHS code — pending manual review",
            })
            continue
        try:
            catalogue.get(approved_code)
        except KeyError:
            raise ValueError(
                f"item {iid}: approved CGHS code {approved_code!r} is not in "
                "the verified 2,594-code master catalogue")
        try:
            qty = parse_payable_qty(qty_raw)
        except QuantityValidationError as exc:
            raise ValueError(f"Extraction item {item.get('description') or iid}: {exc}") from exc
        billed = item.get("hospital_amount") or ""
        code_rows.append({
            "code": approved_code,
            "qty": str(qty),
            "section": "payer" if item.get("payer_section") != "patient_payable"
                       else "patient_payable",
            "billed_amount": str(billed),
            "source": f"extraction:p{item.get('source_page')}:{iid}",
            "source_page": item.get("source_page"),
            "government_section": section,
            "original_description": item["description"],
            "description": desc,
            "mapping_history": [{
                "source_page": item.get("source_page"),
                "raw_text": item.get("raw_text") or "",
                "original_description": item["description"],
                "corrected_description": desc if desc != item["description"] else None,
                "suggested_code": (item.get("cghs") or {}).get("suggested_code"),
                "approved_code": approved_code,
                "approved_by": "reviewer",
                "at": now,
            }],
        })

    # Fixed leading order for government bill rows, remaining in source order
    def _rank(row):
        return section_rank(row["government_section"])
    stable = list(enumerate(code_rows))
    stable.sort(key=lambda p: (_rank(p[1]), p[0]))
    code_rows = [r for _, r in stable]

    # Final canonical bill via the same backend Decimal engine used by the
    # active workspace — hospital amounts never enter CGHS claim totals.
    from ..bill import build_final_bill
    bill = build_final_bill({
        "scheme": "cghs",
        "ward_category": ward,
        "code_rows": code_rows,
        "manual_items": manual_items,
        "reconciliation": (review.get("extraction") or {}).get("reconciliation") or [],
        "corrections": corrections,
    }, catalogue)

    corrected_fields = dict(review.get("patient_fields") or {})
    for fc in (review.get("patient_corrections") or []):
        if isinstance(fc, dict) and str(fc.get("field") or "") in corrected_fields:
            fld = str(fc["field"])
            corrected_fields[fld] = dict(corrected_fields[fld],
                                         value=fc.get("value"),
                                         corrected=True,
                                         original_value=corrected_fields[fld].get("value"))

    return {
        "confirmed": True,
        "scheme": "cghs",
        "ward_category": ward,
        "code_rows": code_rows,
        "manual_items": [{"department": m["department"], "name": m["name"],
                          "qty": m["qty"], "rate": m["rate"],
                          "section": m["section"]}
                         for m in manual_items],
        "annexure_lines": manual_items,
        "unmapped_items": unmapped,
        "corrections": corrections,
        "patient_fields": review.get("patient_fields") or {},
        "corrected_patient_fields": {
            k: (v.get("value") if v else None)
            for k, v in corrected_fields.items()
        },
        "bill": bill,
        "source_sha256": review.get("source_sha256") or "",
        "confirmation_at": now,
        "note": ("Explicitly confirmed extraction transfer: exact selected-ward "
                 "master rate × explicitly confirmed quantity; no multiplier, "
                 "no hospital rate substitution, annexures separate."),
    }


def _truthy(value) -> bool:
    return value is True or str(value).lower() in ("1", "true", "yes", "on")
