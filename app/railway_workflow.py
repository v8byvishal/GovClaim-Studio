"""Phase 9.5 — Railway 4-step workflow domain logic (Section D).

The hospital PDF is the SOURCE for every Railway claim. There is no
portal paste step anywhere in this module — portal text is never read,
never parsed and never required. The four workflow steps are:

  1  Hospital Bill      — upload PDF, extract patient/bill + dept rows
  2  Department Review  — review extracted department line items
  3  Codes & Corrections — add manual codes, correct rows, void rows,
                           approve duplicate merges
  4  Final Bill         — consolidated internal Railway bill

Domain pieces:

* Manual items (``Add New Item / Code``) with an explicit reason and an
  explicit user-entered rate — a default rate is NEVER invented.
* Row corrections keep TWO representations: the original extracted
  values (evidence, never overwritten) and the approved corrected
  values, with a full audit trail (original / new / reason / user /
  datetime).
* Safe void/cancel with reason — extraction rows are never deleted.
* Consolidation reuses the Phase 4 duplicate engine for suggestions;
  merges happen only on explicit approval. Approved merges sum qty and
  amounts exactly (Decimal / integer paise), preserve each original
  rate, link every source row and never double-count.
  Identical source rates → the common rate; differing rates →
  ``Multiple source rates — see item details`` (never an average).
* The final bill is labelled ``FINAL — INTERNAL RAILWAY CONSOLIDATED
  BILL`` and never claims an official Railway submission format.
"""
from __future__ import annotations

import json
import os
import secrets
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

from .money import money_str, parse_money, quantize_paise, to_paise

__all__ = [
    "RailwayWorkflowError", "MULTIPLE_RATES_LABEL",
    "validate_manual_item", "normalize_manual_item",
    "custom_codes_file", "list_custom_codes", "add_custom_code",
    "make_correction", "make_void", "apply_corrections",
    "consolidate", "validate_final_railway",
]

MULTIPLE_RATES_LABEL = "Multiple source rates — see item details"

# UI correction field -> extraction item key
CORRECTION_FIELDS = {
    "code": "service_code",
    "description": "item_name",
    "quantity": "qty",
    "unit": "unit",
    "rate": "unit_rate",
    "amount": "amount",
    "payer_category": "section",
}
# "department" is handled separately (it moves the row between
# department groups in the effective view without touching evidence).

MANUAL_ITEM_REQUIRED = ("code", "description", "department",
                        "payer_category", "qty", "unit", "reason")


class RailwayWorkflowError(ValueError):
    """Invalid Railway workflow payload or unsafe transition."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Manual items (Add New Item / Code)
# ---------------------------------------------------------------------------
def validate_manual_item(payload: dict) -> dict:
    """Validate a manual Railway item. The rate and amount must be
    explicitly entered by the user (or the item marked pass-through) —
    no default rate is ever invented here or anywhere else."""
    if not isinstance(payload, dict):
        raise RailwayWorkflowError("manual item must be an object")
    for key in MANUAL_ITEM_REQUIRED:
        if not str(payload.get(key) or "").strip():
            raise RailwayWorkflowError(f"manual item missing field: {key}")
    qty_raw = str(payload.get("qty")).strip()
    try:
        qty = Decimal(qty_raw)
    except (InvalidOperation, ValueError):
        raise RailwayWorkflowError(
            f"invalid quantity: {qty_raw!r}") from None
    if qty < 0:
        raise RailwayWorkflowError("quantity cannot be negative")
    rate_raw = payload.get("rate")
    amount_raw = payload.get("amount")
    if rate_raw is None or str(rate_raw).strip() == "" \
            or amount_raw is None or str(amount_raw).strip() == "":
        raise RailwayWorkflowError(
            "rate and amount are required — enter the rate you approve "
            "or use source pass-through; no default rate is invented")
    try:
        rate = parse_money(str(rate_raw))
        amount = parse_money(str(amount_raw))
    except (InvalidOperation, ValueError) as exc:
        raise RailwayWorkflowError(f"invalid money value: {exc}") from exc
    if rate < 0 or amount < 0:
        raise RailwayWorkflowError("rate and amount cannot be negative")
    approval = str(payload.get("approval") or "pending")
    if approval not in ("pending", "approved"):
        raise RailwayWorkflowError(
            "approval must be 'pending' or 'approved'")
    return {
        "code": str(payload["code"]).strip(),
        "description": str(payload["description"]).strip(),
        "department": str(payload["department"]).strip(),
        "payer_category": str(payload["payer_category"]).strip(),
        "qty": str(qty),
        "unit": str(payload["unit"]).strip(),
        "rate": money_str(rate),
        "amount": money_str(amount),
        "rate_type": ("pass_through" if rate == 0 else "fixed"),
        "reason": str(payload["reason"]).strip(),
        "approval": approval,
        "save_to_list": bool(payload.get("save_to_list")),
        "code_source": str(payload.get("code_source") or "custom"),
    }


def normalize_manual_item(payload: dict, at: Optional[str] = None,
                          by: str = "user") -> dict:
    item = validate_manual_item(payload)
    item["item_id"] = "rmi-" + secrets.token_hex(5)
    item["created_at"] = at or _now()
    item["created_by"] = by
    item.setdefault("history", [])
    item["history"].append({
        "action": "add", "at": item["created_at"], "by": by,
        "rate": item["rate"], "amount": item["amount"],
        "reason": item["reason"], "approval": item["approval"],
    })
    if item["approval"] == "approved":
        item["approved_at"] = item["created_at"]
        item["approved_by"] = by
    return item


def custom_codes_file() -> Path:
    """Railway Custom Codes list — a SEPARATE list (never the CGHS
    catalogue, never the Railway master catalogue)."""
    env = os.environ.get("GOVCLAIM_CUSTOM_CODES_PATH")
    if env:
        return Path(env)
    from .paths import is_frozen, resource_root, user_data_dir
    if is_frozen():
        return user_data_dir() / "railway_custom_codes.json"
    return resource_root() / "data" / "railway_custom_codes.json"


def _load_codes() -> dict:
    try:
        data = json.loads(custom_codes_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("codes"), list):
        data = {"version": 1, "codes": []}
    return data


def _store_codes(data: dict) -> None:
    path = custom_codes_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(tmp, path)


def list_custom_codes() -> list:
    return [dict(c) for c in _load_codes()["codes"]]


def add_custom_code(item: dict, by: str = "user") -> dict:
    """Save a manual Railway code into the Railway Custom Codes list.
    Duplicate codes update the existing entry (with history) instead of
    creating a second row."""
    clean = validate_manual_item(item)
    data = _load_codes()
    now = _now()
    rec = None
    for existing in data["codes"]:
        if str(existing.get("code") or "").strip().lower() \
                == clean["code"].lower():
            rec = existing
            break
    if rec is None:
        rec = {"code": clean["code"], "created_at": now,
               "history": []}
        data["codes"].append(rec)
    rec.update({
        "description": clean["description"],
        "department": clean["department"],
        "payer_category": clean["payer_category"],
        "unit": clean["unit"],
        "rate": clean["rate"],
        "rate_type": clean["rate_type"],
        "updated_at": now,
    })
    rec.setdefault("history", []).append({
        "action": "add" if rec.get("created_at") == now else "update",
        "at": now, "by": by, "rate": clean["rate"],
        "reason": clean["reason"],
    })
    _store_codes(data)
    return dict(rec)


# ---------------------------------------------------------------------------
# Corrections & voids (extraction evidence is never overwritten)
# ---------------------------------------------------------------------------
def _locate(extraction: dict, dept_idx: int, item_idx: int):
    depts = (extraction or {}).get("departments") or []
    if not (0 <= dept_idx < len(depts)):
        raise RailwayWorkflowError(
            f"department index out of range: {dept_idx}")
    items = depts[dept_idx].get("items") or []
    if not (0 <= item_idx < len(items)):
        raise RailwayWorkflowError(f"item index out of range: {item_idx}")
    return depts[dept_idx], items[item_idx]


def make_correction(extraction: dict, dept_idx: int, item_idx: int,
                    changes: dict, reason: str, by: str = "user",
                    at: Optional[str] = None) -> dict:
    """Record an approved correction for one extracted row.

    The record keeps the ORIGINAL extracted value and the APPROVED
    CORRECTED value for every changed field — two separate
    representations plus reason / user / datetime. The extraction
    snapshot itself is never modified.
    """
    if not isinstance(changes, dict) or not changes:
        raise RailwayWorkflowError("correction changes are required")
    if not str(reason or "").strip():
        raise RailwayWorkflowError(
            "reason is required for a correction")
    dept, item = _locate(extraction, dept_idx, item_idx)
    allowed = set(CORRECTION_FIELDS) | {"department"}
    unknown = set(changes) - allowed
    if unknown:
        raise RailwayWorkflowError(
            "unknown correction field(s): " + ", ".join(sorted(unknown)))
    now = at or _now()
    change_records = {}
    for field, new_value in changes.items():
        if field == "department":
            original = str(dept.get("name") or "")
            new_v = str(new_value or "").strip()
            if not new_v:
                raise RailwayWorkflowError(
                    "department correction cannot be empty")
            change_records["department"] = {
                "field": "department", "original": original, "new": new_v,
            }
            continue
        key = CORRECTION_FIELDS[field]
        original = item.get(key)
        new_v = str(new_value).strip() if new_value is not None else ""
        if not new_v:
            raise RailwayWorkflowError(
                f"correction for {field} cannot be empty")
        if field in ("rate", "amount"):
            try:
                new_v = money_str(parse_money(new_v))
            except (InvalidOperation, ValueError) as exc:
                raise RailwayWorkflowError(
                    f"invalid corrected {field}: {exc}") from exc
        if field == "quantity":
            try:
                q = Decimal(new_v)
            except (InvalidOperation, ValueError):
                raise RailwayWorkflowError(
                    f"invalid corrected quantity: {new_v!r}") from None
            if q < 0:
                raise RailwayWorkflowError(
                    "corrected quantity cannot be negative")
            new_v = str(q)
        if str(original) == new_v:
            continue
        change_records[field] = {
            "field": field, "key": key,
            "original": original, "new": new_v,
        }
    if not change_records:
        raise RailwayWorkflowError(
            "correction would not change any value")
    return {
        "correction_id": "rwc-" + secrets.token_hex(5),
        "dept_index": dept_idx,
        "item_index": item_idx,
        "department": str(dept.get("name") or ""),
        "sl_no": str(item.get("sl_no") or ""),
        "item_name": str(item.get("item_name") or ""),
        "changes": change_records,
        "reason": str(reason).strip(),
        "user": by,
        "at": now,
        "status": "approved",
        "approved_at": now,
        "approved_by": by,
    }


def make_void(extraction: dict, dept_idx: int, item_idx: int,
              reason: str, by: str = "user",
              at: Optional[str] = None) -> dict:
    """Safe void/cancel of an extracted row — the row stays in the
    extraction (evidence), it is only excluded from consolidation."""
    if not str(reason or "").strip():
        raise RailwayWorkflowError("reason is required to void a row")
    dept, item = _locate(extraction, dept_idx, item_idx)
    return {
        "void_id": "rwv-" + secrets.token_hex(5),
        "dept_index": dept_idx,
        "item_index": item_idx,
        "department": str(dept.get("name") or ""),
        "sl_no": str(item.get("sl_no") or ""),
        "item_name": str(item.get("item_name") or ""),
        "original_amount": item.get("amount"),
        "reason": str(reason).strip(),
        "user": by,
        "at": at or _now(),
        "status": "voided",
    }


def apply_corrections(extraction: dict, corrections: list) -> dict:
    """Effective view of the extraction with approved corrections
    applied IN MEMORY. Returns {(dept_idx, item_idx): effective_item};
    every effective item carries ``original_row`` (evidence) and
    ``corrected_fields`` (the approved changes)."""
    effective: dict = {}
    depts = (extraction or {}).get("departments") or []
    approved = [c for c in (corrections or [])
                if isinstance(c, dict) and c.get("status") == "approved"]
    for di, dept in enumerate(depts):
        for ii, item in enumerate(dept.get("items") or []):
            row = dict(item)
            row["original_row"] = dict(item)
            row["corrected_fields"] = {}
            row["_effective_department"] = str(dept.get("name") or "")
            for c in approved:
                if c.get("dept_index") != di or c.get("item_index") != ii:
                    continue
                for field, ch in (c.get("changes") or {}).items():
                    if field == "department":
                        row["_effective_department"] = str(ch.get("new"))
                    else:
                        key = ch.get("key") or CORRECTION_FIELDS.get(field)
                        if key:
                            row[key] = ch.get("new")
                            row["corrected_fields"][field] = {
                                "original": ch.get("original"),
                                "new": ch.get("new"),
                                "correction_id": c.get("correction_id"),
                                "reason": c.get("reason"),
                                "user": c.get("user"),
                                "at": c.get("at"),
                            }
            row["_department"] = row.pop("_effective_department")
            effective[(di, ii)] = row
    return effective


# ---------------------------------------------------------------------------
# Consolidation for the final bill
# ---------------------------------------------------------------------------
def _money_or_none(value) -> Optional[Decimal]:
    if value in (None, "", "—"):
        return None
    try:
        return parse_money(str(value))
    except (InvalidOperation, ValueError):
        return None


def _rate_display(rates: list) -> Optional[str]:
    distinct = []
    for r in rates:
        if r not in (None, "") and r not in distinct:
            distinct.append(r)
    if not distinct:
        return None
    if len(distinct) == 1:
        return str(distinct[0])
    return MULTIPLE_RATES_LABEL


def consolidate(claim: dict, at: Optional[str] = None) -> dict:
    """Build the approved consolidation for the final Railway bill.

    Inputs: extraction + approved corrections + approved duplicate
    merges (Phase 4 engine) + approved manual items + voids. Nothing is
    merged or corrected automatically; pending manual items are excluded
    from totals and reported as blocking.
    """
    ext = claim.get("extraction") or {}
    corrections = claim.get("railway_corrections") or []
    voids = claim.get("railway_voids") or []
    manual = claim.get("railway_manual_items") or []
    decisions = claim.get("duplicate_decisions") or []
    now = at or _now()

    voided = {(v.get("dept_index"), v.get("item_index"))
              for v in voids if isinstance(v, dict)
              and v.get("status") == "voided"}
    effective = apply_corrections(ext, corrections)

    # --- approved merges via the Phase 4 engine -------------------------
    from .duplicates import analyze, build_merged, find_group
    analysis = analyze(ext) if ext.get("departments") else {"groups": []}
    merged_lines = []
    covered: set = set()
    adjustment_history = []
    for d in decisions:
        if not isinstance(d, dict):
            continue
        if d.get("decision") != "approved" or d.get("status") == "undone":
            continue
        group = find_group(analysis, d.get("candidate_id"))
        if group is None:
            continue
        rows = [r for r in group.get("rows", [])
                if (r.get("dept_index"), r.get("item_index")) not in voided]
        if len(rows) < 2:
            continue
        g = dict(group)
        g["rows"] = rows
        g["row_count"] = len(rows)
        merged = build_merged(g, now)
        covered.update((r.get("dept_index"), r.get("item_index"))
                       for r in rows)
        merged_lines.append({
            "kind": "merged",
            "candidate_id": merged["candidate_id"],
            "department": merged["department"],
            "payer_group": merged["payer_group"],
            "item_name": merged.get("base_name") or "",
            "description": (merged.get("base_name") or "")
                           + f" (consolidated {len(rows)} source rows)",
            "qty": merged["qty_total"],
            "unit": merged.get("unit") or "",
            "amount": merged["amount_total"],
            "rate": _rate_display([r.get("unit_rate")
                                   for r in merged["rates"]]),
            "rate_difference": merged.get("rate_difference"),
            "source_rows": merged["source_rows"],
            "rates": merged["rates"],
            "row_count": merged["row_count"],
        })
        adjustment_history.append({
            "type": "merge", "at": now, "candidate_id": merged["candidate_id"],
            "department": merged["department"],
            "rows": [{"dept_index": r.get("dept_index"),
                      "item_index": r.get("item_index"),
                      "sl_no": r.get("sl_no")} for r in rows],
            "qty_total": merged["qty_total"],
            "amount_total": merged["amount_total"],
            "rates": merged["rates"],
        })

    # --- plain lines (not merged, not voided) ---------------------------
    lines = []
    for (di, ii), row in effective.items():
        if (di, ii) in voided or (di, ii) in covered:
            continue
        lines.append({
            "kind": "line",
            "dept_index": di,
            "item_index": ii,
            "department": row.get("_department") or "",
            "payer_group": row.get("section") or "",
            "sl_no": row.get("sl_no") or "",
            "item_name": row.get("item_name") or "",
            "service_code": row.get("service_code") or "",
            "qty": row.get("qty"),
            "unit": row.get("unit") or "",
            "rate": row.get("unit_rate"),
            "amount": row.get("amount"),
            "source_page": row.get("source_page"),
            "original_row": row.get("original_row"),
            "corrected_fields": row.get("corrected_fields") or {},
        })
        if row.get("corrected_fields"):
            adjustment_history.append({
                "type": "correction", "at": now,
                "dept_index": di, "item_index": ii,
                "sl_no": row.get("sl_no"),
                "changes": row.get("corrected_fields"),
            })

    # --- voids into the adjustment history ------------------------------
    for v in voids:
        if isinstance(v, dict) and v.get("status") == "voided":
            adjustment_history.append({
                "type": "void", "at": v.get("at"), "void_id": v.get("void_id"),
                "department": v.get("department"), "sl_no": v.get("sl_no"),
                "item_name": v.get("item_name"),
                "original_amount": v.get("original_amount"),
                "reason": v.get("reason"), "user": v.get("user"),
            })

    # --- manual items (approved only count) ----------------------------
    manual_lines, pending_manual = [], []
    for m in manual:
        if not isinstance(m, dict):
            continue
        entry = {
            "kind": "manual",
            "item_id": m.get("item_id"),
            "department": m.get("department") or "",
            "payer_group": m.get("payer_category") or "",
            "service_code": m.get("code") or "",
            "item_name": m.get("description") or "",
            "qty": m.get("qty"),
            "unit": m.get("unit") or "",
            "rate": m.get("rate"),
            "amount": m.get("amount"),
            "rate_type": m.get("rate_type"),
            "approval": m.get("approval") or "pending",
            "reason": m.get("reason") or "",
            "created_at": m.get("created_at"),
        }
        if entry["approval"] == "approved":
            manual_lines.append(entry)
            adjustment_history.append({
                "type": "manual_item", "at": m.get("approved_at")
                or m.get("created_at"), "item_id": entry["item_id"],
                "code": entry["service_code"],
                "description": entry["item_name"],
                "amount": entry["amount"], "reason": entry["reason"],
            })
        else:
            pending_manual.append(entry)

    # --- group everything by (department, payer group) ------------------
    dept_order = []
    buckets: dict = {}
    for collection in (lines, merged_lines, manual_lines):
        for row in collection:
            key = (row.get("department") or "", row.get("payer_group") or "")
            if key not in buckets:
                buckets[key] = []
                if key[0] not in dept_order:
                    dept_order.append(key[0])
            buckets[key].append(row)
    departments = []
    for name in dept_order:
        groups = [{"payer_group": pg, "rows": rows}
                  for (dn, pg), rows in buckets.items() if dn == name]
        departments.append({"department": name, "payer_groups": groups})

    # --- totals (Decimal / integer paise) ------------------------------
    def _sum(rows, key="amount") -> Decimal:
        total = Decimal(0)
        for r in rows:
            v = _money_or_none(r.get(key))
            if v is not None:
                total += v
        return quantize_paise(total)

    line_total = _sum(lines)
    merged_total = _sum(merged_lines)
    manual_total = _sum(manual_lines)
    consolidated_total = quantize_paise(line_total + merged_total
                                        + manual_total)
    # source totals over the ORIGINAL extraction (each row once)
    source_total = Decimal(0)
    voided_total = Decimal(0)
    for (di, ii), row in effective.items():
        v = _money_or_none((row.get("original_row") or {}).get("amount"))
        if v is None:
            continue
        if (di, ii) in voided:
            voided_total += v
        else:
            source_total += v
    effective_total = Decimal(0)
    for (di, ii), row in effective.items():
        if (di, ii) in voided:
            continue
        v = _money_or_none(row.get("amount"))
        if v is not None:
            effective_total += v
    source_total = quantize_paise(source_total)
    voided_total = quantize_paise(voided_total)
    effective_total = quantize_paise(effective_total)
    lines_plus_merged = quantize_paise(line_total + merged_total)

    warnings = []
    if voided_total != 0:
        warnings.append({
            "code": "rows_voided",
            "message": f"{len(voided)} voided row(s) totalling "
                       f"{money_str(voided_total)} are excluded from the "
                       "consolidated bill (kept in extraction evidence)",
        })
    if effective_total != source_total:
        warnings.append({
            "code": "corrections_changed_amounts",
            "message": "approved amount corrections changed the source "
                       f"total: source {money_str(source_total)} → "
                       f"corrected {money_str(effective_total)}",
        })
    if lines_plus_merged != effective_total:
        warnings.append({
            "code": "consolidation_mismatch",
            "message": "consolidated lines do not reconcile with the "
                       f"corrected source total ({money_str(lines_plus_merged)} "
                       f"vs {money_str(effective_total)}) — review required",
        })
    for m in pending_manual:
        warnings.append({
            "code": "manual_item_pending",
            "message": f"manual item {m.get('service_code')!r} is pending "
                       "approval and is EXCLUDED from totals",
        })

    return {
        "generated_at": now,
        "departments": departments,
        "totals": {
            "source_total": money_str(source_total),
            "voided_total": money_str(voided_total),
            "corrected_source_total": money_str(effective_total),
            "lines_total": money_str(line_total),
            "merged_total": money_str(merged_total),
            "manual_total": money_str(manual_total),
            "consolidated_total": money_str(consolidated_total),
        },
        "counts": {
            "lines": len(lines),
            "merged_groups": len(merged_lines),
            "manual_approved": len(manual_lines),
            "manual_pending": len(pending_manual),
            "voided": len(voided),
            "corrections": len([c for c in corrections
                                if isinstance(c, dict)
                                and c.get("status") == "approved"]),
        },
        "pending_manual": pending_manual,
        "warnings": warnings,
        "adjustment_history": adjustment_history,
    }


def validate_final_railway(claim: dict,
                           consolidated: Optional[dict] = None) -> dict:
    """Blocking gate for the internal final Railway bill.

    Deliberately DIFFERENT from the CGHS draft gate: no portal paste is
    ever required, no master catalogue import is required (the source
    hospital PDF, approved corrections, approved merges and approved
    custom/local codes are the inputs), and nothing claims an official
    Railway submission format.
    """
    if consolidated is None:
        consolidated = consolidate(claim)
    blocking, notices, warnings = [], [], []

    def block(code, message):
        blocking.append({"code": code, "message": message})

    ext = claim.get("extraction") or {}
    if not ext.get("departments"):
        block("missing_extraction",
              "No hospital bill extraction is attached — the final "
              "Railway bill is built from the hospital PDF source.")
    patient_name = str((claim.get("patient") or {}).get("patient_name")
                       or "").strip()
    if not patient_name:
        block("missing_patient_name",
              "Required patient field missing: patient name is empty.")
    bill = claim.get("bill") or {}
    if not any(str(bill.get(k) or "").strip()
               for k in ("bill_number",)):
        ident = claim.get("patient") or {}
        if not any(str(ident.get(k) or "").strip()
                   for k in ("uhid", "ip_number")):
            block("missing_bill_identifier",
                  "Required identifier missing: provide the hospital "
                  "bill number, UHID or IP number.")

    # duplicate review must be resolved (suggestions are never merged
    # automatically — approval is mandatory)
    from .duplicates import analyze, find_group
    dup = analyze(ext) if ext.get("departments") else {"groups": []}
    pending_groups = []
    for g in dup.get("groups") or []:
        active = None
        for d in claim.get("duplicate_decisions") or []:
            if isinstance(d, dict) \
                    and d.get("candidate_id") == g.get("candidate_id") \
                    and d.get("decision") in ("approved", "rejected") \
                    and d.get("status") != "undone":
                active = d
                break
        if active is None:
            pending_groups.append(g.get("candidate_id"))
    if pending_groups:
        block("unresolved_duplicate_candidates",
              f"{len(pending_groups)} duplicate candidate group(s) "
              "awaiting review (approve / reject) — nothing is merged "
              "automatically.")

    if consolidated.get("pending_manual"):
        block("manual_item_pending",
              f"{len(consolidated['pending_manual'])} manual item(s) are "
              "pending approval — approve or remove them before "
              "generating the final bill.")

    errors = [w for w in (ext.get("warnings") or [])
              if w.get("severity") == "error"]
    if errors:
        block("extraction_errors",
              f"{len(errors)} extraction error(s) must be reviewed: "
              + "; ".join(f"{w.get('code')}: {w.get('message')}"
                          for w in errors[:3]))

    notices.append({
        "code": "internal_consolidated_bill",
        "message": "FINAL — INTERNAL RAILWAY CONSOLIDATED BILL: an "
                   "internal consolidation from the hospital PDF source. "
                   "It is NOT an official Railway submission format and "
                   "makes no claim to be one.",
    })
    notices.append({
        "code": "no_portal_paste_required",
        "message": "No Railway portal paste is required or used — the "
                   "hospital PDF is the only source document.",
    })
    notices.append({
        "code": "production_rates_disabled",
        "message": "Semi-Private base-rate column is unconfirmed — no "
                   "production rate calculation appears in this document.",
    })
    warnings.extend(consolidated.get("warnings") or [])
    return {"blocking": blocking, "notices": notices,
            "warnings": warnings}
