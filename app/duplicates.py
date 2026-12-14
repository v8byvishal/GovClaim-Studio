"""Phase 4 — deterministic duplicate detection, review and reversible merge.

Scope: medicines, injections and consumables extracted from hospital bills.
Service-type rows (consultations, investigations, room rent, procedures,
packages, …) are out of scope — repeated service charges are normal billing,
not duplicate products.

Design rules (Phase 4 brief):

* **Deterministic only** — no AI/unverified decisions; every candidate,
  block and merge is produced by the rules below and is reproducible.
* **Candidate identification** groups rows by
  ``(department, payer group, base name)`` where the base name is the
  normalized item name with strength/pack/form tokens removed. PMIS/HSN
  references and rate are *evidence*, never identity — different PMIS
  references alone never prevent a match, and different rates never block
  one (the rate difference is displayed and preserved on merge).
* **Strict identity safeguards** — within a group, differences in strength,
  formulation, measurement unit or pack size (when both rows carry the
  value) make the group BLOCKED: approval is refused server-side.
  Missing strength/form/unit raises the review requirement
  (``confidence="review"`` + explicit acknowledgement to approve); it is
  never treated as proof of equivalence. Different payer groups or
  departments are never grouped at all.
* **Never merge on similar names** — grouping requires exact equality of
  the normalized name (fuzzy similarity produces no candidate).
* **Merging is human-only** — nothing is ever merged automatically; the
  server records approval/rejection/separate/undo actions with timestamps
  and full history inside the encrypted claim draft.
* **Merged results** are separate objects linked to every source row:
  quantities and amounts are summed with Decimal/paise arithmetic, every
  original rate and per-row amount is retained, differing rates are flagged
  in the audit record, and no source row, department or payer group is
  modified — so nothing can double-count.
* **Composite `+` lines** are decomposed for display only: the original
  billed row (qty/amount) is preserved untouched and
  ``financial_split`` is always false — code decomposition is never
  financial splitting.
"""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from typing import Optional

from .money import money_str, parse_money, to_paise

__all__ = [
    "analyze", "find_group", "build_merged", "validate_decisions",
    "decompose_composites", "SCOPE_NOTE",
]

SCOPE_NOTE = (
    "deterministic rules only; medicines/injections/consumables within one "
    "department and payer group; service rows out of scope"
)

# ---------------------------------------------------------------------------
# Deterministic linguistic extraction (name -> strength / form / pack)
# ---------------------------------------------------------------------------

# Ordered, word-boundary formulation tokens (first match wins).
_FORM_TOKENS = [
    # medicines
    (r"\bINJECTIONS?\b|\bINJ\b", "injection"),
    (r"\bTABLETS?\b|\bTABS?\b", "tablet"),
    (r"\bCAPSULES?\b|\bCAPS?\b", "capsule"),
    (r"\bSYRUPS?\b", "syrup"),
    (r"\bSUSPENSIONS?\b", "suspension"),
    (r"\bSUPPOSITOR(?:Y|IES)\b", "suppository"),
    (r"\bOINTMENTS?\b", "ointment"),
    (r"\bCREAMS?\b", "cream"),
    (r"\bGELS?\b", "gel"),
    (r"\bPASTES?\b", "paste"),
    (r"\bNEBULES?\b|\bNEBULAE\b", "nebule"),
    (r"\bSOLUTIONS?\b", "solution"),
    (r"\bDROPS?\b", "drops"),
    (r"\bSPRAYS?\b", "spray"),
    (r"\bINHALERS?\b", "inhaler"),
    (r"\bPATCH(?:ES)?\b", "patch"),
    (r"\bGRANULES?\b", "granules"),
    (r"\bSACHETS?\b", "sachet"),
    (r"\bPOWDERS?\b|\bPOWDER\b", "powder"),
    (r"\bENEMAS?\b", "enema"),
    # consumables / devices
    (r"\bSYRINGES?\b", "syringe"),
    (r"\bCATHETERS?\b", "catheter"),
    (r"\bNEEDLES?\b", "needle"),
    (r"\bGAUZES?\b|\bSWABS?\b", "gauze"),
    (r"\bPADS?\b", "pad"),
    (r"\bGLOVES?\b", "glove"),
    (r"\bDRESSINGS?\b", "dressing"),
    (r"\bSETS?\b", "set"),
    (r"\bBAGS?\b", "bag"),
    (r"\bTUBES?\b", "tube"),
    (r"\bDRIPS?\b", "drip"),
    (r"\bCANNULAS?\b|\bCANULAS?\b", "cannula"),
    (r"\bSTENTS?\b", "stent"),
    (r"\bSHEATHS?\b", "sheath"),
    (r"\bWIRES?\b", "wire"),
    (r"\bCLIPS?\b", "clip"),
    (r"\bTRAYS?\b", "tray"),
    (r"\bBOTTLES?\b", "bottle"),
    (r"\bFILTERS?\b", "filter"),
]
_FORM_RES = [(re.compile(p, re.I), canon) for p, canon in _FORM_TOKENS]

# Strength / size tokens: <number><unit>. Unit normalization keeps genuinely
# different measurements distinct (mg vs mcg vs ml …).
_STRENGTH_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*"
    r"(MCG|UG|MG|GM|G|ML|L|IU|MEQ|PERCENT|PPM|FR|MM|CM|KG|%)\b",
    re.I,
)
_STRENGTH_UNIT_NORM = {
    "UG": "MCG", "MCG": "MCG", "MG": "MG", "GM": "G", "G": "G",
    "ML": "ML", "L": "L", "IU": "IU", "MEQ": "MEQ", "PERCENT": "%",
    "%": "%", "PPM": "PPM", "FR": "FR", "MM": "MM", "CM": "CM", "KG": "KG",
}
# Pack size: 10's / 10,S / 10S / 10 PCS / 10 PIECES
_PACK_RE = re.compile(
    r"\b(\d+)\s*(?:'S|,S|\s*S\b|PCS|PIECES|TABLETS|CAPS|TABS)\b", re.I)

_WS_RE = re.compile(r"\s+")
# Decimal points inside numbers survive normalization (1.5GM stays 1.5GM);
# every other non-alphanumeric character becomes a space.
_DOT_BETWEEN_DIGITS = re.compile(r"(?<=\d)\.(?=\d)")
_NON_ALNUM_RE = re.compile(r"[^A-Z0-9\x00]+")

_MEDICINE_HINT = re.compile(
    r"\b(?:INJ|TAB|CAP|SYRUP|SUSPENSION|SUPPOSITOR|OINTMENT|CREAM|GEL|"
    r"NEBULE|SOLUTION|DROPS|SPRAY|INHALER|PATCH|GRANULE|SACHET|POWDER|"
    r"ENEMA|INJECTION|TABLET|CAPSULE)\b", re.I)
_CONSUMABLE_HINT = re.compile(
    r"\b(?:SYRINGE|CATHETER|NEEDLE|GAUZE|SWAB|PAD|GLOVE|DRESSING|SET|BAG|"
    r"TUBE|DRIP|CANNULA|CANULA|STENT|SHEATH|WIRE|CLIP|TRAY|BOTTLE|FILTER|"
    r"FOIL|CORK|LINE)\b", re.I)

_OUT_OF_SCOPE_DEPT = re.compile(
    r"consultation|investigation|profile|room rent|physio|package|"
    r"procedure|blood bank|equipment|hospital services|medical services",
    re.I)


def _norm_name(text: str) -> str:
    """Uppercase alphanumeric normalization — exact matching only.
    Decimal points between digits are preserved so strengths like 1.5GM
    normalize correctly."""
    t = _DOT_BETWEEN_DIGITS.sub("\x00", (text or "").upper())
    t = _NON_ALNUM_RE.sub(" ", t)
    return _WS_RE.sub(" ", t).strip().replace("\x00", ".")


def extract_strengths(text: str) -> list:
    """Normalized strength/size tokens, e.g. ['10ML', '500MG'] (sorted)."""
    out = set()
    for m in _STRENGTH_RE.finditer(text or ""):
        num, unit = m.group(1), m.group(2).upper()
        unit = _STRENGTH_UNIT_NORM.get(unit, unit)
        out.add(f"{num}{unit}")
    return sorted(out)


def extract_form(text: str) -> Optional[str]:
    """First matching formulation/dosage-form token (deterministic order)."""
    for rx, canon in _FORM_RES:
        if rx.search(text or ""):
            return canon
    return None


def extract_pack(text: str) -> Optional[str]:
    """Pack-size count token, e.g. \"10's\" -> '10'. Last match wins
    (packs print at the end of product names)."""
    last = None
    for m in _PACK_RE.finditer(text or ""):
        last = m.group(1)
    return last


def base_name(norm: str) -> str:
    """Normalized name with strength / pack / form tokens removed.

    This is what groups 'GUFIMER-S 1.5GM INJECTION' with
    'GUFIMER-S 1GM INJECTION' as a *candidate* (so the strength difference
    can be shown and blocked), while still requiring exact equality of the
    remaining tokens — similar names never group.
    """
    s = norm
    for m in _STRENGTH_RE.finditer(s):
        s = s.replace(m.group(0), " ")
    for m in _PACK_RE.finditer(s):
        s = s.replace(m.group(0), " ")
    for rx, _canon in _FORM_RES:
        s = rx.sub(" ", s)
    return _WS_RE.sub(" ", s).strip()


def item_scope(item: dict) -> Optional[str]:
    """'medicine' | 'consumable' | None (out of duplicate scope)."""
    dept = str(item.get("department") or "")
    name = f"{item.get('item_name') or ''} {item.get('description_raw') or ''}"
    if _OUT_OF_SCOPE_DEPT.search(dept):
        # pharmacy/consumable products are still in scope inside mixed depts
        if not (re.search(r"pharmacy|consumable", dept, re.I)
                or _MEDICINE_HINT.search(name) or _CONSUMABLE_HINT.search(name)):
            return None
    if re.search(r"pharmacy", dept, re.I):
        return "medicine"
    if re.search(r"consumable", dept, re.I):
        return "consumable"
    if _MEDICINE_HINT.search(name):
        return "medicine"
    if _CONSUMABLE_HINT.search(name):
        return "consumable"
    return None


# ---------------------------------------------------------------------------
# Candidate analysis
# ---------------------------------------------------------------------------

def _row_ref(item: dict, dept_idx: int, item_idx: int) -> dict:
    return {
        "dept_index": dept_idx,
        "item_index": item_idx,
        "department": item.get("department") or "",
        "section": item.get("section") or "",
        "sl_no": item.get("sl_no") or "",
        "item_name": item.get("item_name") or "",
        "description_raw": item.get("description_raw") or "",
        "service_code": item.get("service_code") or "",
        "hsn": item.get("hsn") or "",
        "pmis_reference": item.get("pmis_reference") or "",
        "qty": item.get("qty"),
        "unit": item.get("unit") or "",
        "unit_rate": item.get("unit_rate"),
        "amount": item.get("amount"),
        "source_page": item.get("source_page"),
    }


def _identity_of(ref: dict, norm: str) -> dict:
    text = f"{ref['item_name']} {ref['description_raw']}"
    return {
        "normalized_name": norm,
        "base_name": base_name(norm),
        "strengths": extract_strengths(text),
        "form": extract_form(text),
        "pack": extract_pack(text),
        "unit": (ref.get("unit") or "").strip().lower() or None,
    }


def _group_id(dept: str, section: str, base: str) -> str:
    return hashlib.sha1(
        f"{dept}|{section}|{base}".encode("utf-8")).hexdigest()[:12]


def _distinct(values) -> list:
    seen = []
    for v in values:
        if v not in seen:
            seen.append(v)
    return seen


def analyze(extraction: dict) -> dict:
    """Deterministic duplicate-candidate analysis of an extraction snapshot.

    Returns {"stats", "groups", "composites"}. Groups are classified
    ``high`` (all identity evidence present and equal), ``review``
    (strength/form/unit missing somewhere — approval needs acknowledgement)
    or ``blocked`` (a hard identity difference — approval is refused).
    """
    if not isinstance(extraction, dict):
        raise TypeError("extraction must be a dict")
    departments = extraction.get("departments") or []

    stats = {
        "items_total": 0,
        "items_in_scope": 0,
        "items_out_of_scope": 0,
        "groups_total": 0,
        "rows_in_groups": 0,
        "groups_high": 0,
        "groups_review": 0,
        "groups_blocked": 0,
        "composites": 0,
    }
    buckets: dict = {}
    for dept_idx, dept in enumerate(departments):
        for item_idx, item in enumerate(dept.get("items") or []):
            stats["items_total"] += 1
            if item_scope(item) is None:
                stats["items_out_of_scope"] += 1
                continue
            stats["items_in_scope"] += 1
            norm = _norm_name(item.get("item_name") or "")
            if len(norm) < 3:
                continue
            ident = _identity_of(_row_ref(item, dept_idx, item_idx), norm)
            base = ident["base_name"]
            if not base or not any(c.isalpha() for c in base):
                continue
            # payer group lives on the ITEM (one department can carry both
            # payer and patient_payable rows) — different payer groups are
            # never grouped together
            payer = str(item.get("section") or dept.get("section") or "")
            key = (dept.get("name") or "", payer, base)
            buckets.setdefault(key, []).append(
                (_row_ref(item, dept_idx, item_idx), ident))

    groups = []
    for (dept, section, base), members in sorted(
            buckets.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        if len(members) < 2:
            continue
        rows = [m[0] for m in members]
        idents = [m[1] for m in members]

        # --- strict identity safeguards (both-sided comparisons only) ----
        block_reasons = []
        missing = {"strength": 0, "form": 0, "unit": 0}
        present_strength = _distinct(
            [tuple(i["strengths"]) for i in idents if i["strengths"]])
        present_forms = _distinct(
            [i["form"] for i in idents if i["form"]])
        present_units = _distinct(
            [i["unit"] for i in idents if i["unit"]])
        present_packs = _distinct(
            [i["pack"] for i in idents if i["pack"]])
        for i in idents:
            if not i["strengths"]:
                missing["strength"] += 1
            if not i["form"]:
                missing["form"] += 1
            if not i["unit"]:
                missing["unit"] += 1
        if len(present_strength) > 1:
            block_reasons.append(
                "different strength: " + " vs ".join(
                    "+".join(s) for s in present_strength))
        if len(present_forms) > 1:
            block_reasons.append(
                "different formulation: " + " vs ".join(present_forms))
        if len(present_units) > 1:
            block_reasons.append(
                "different unit: " + " vs ".join(present_units))
        if len(present_packs) > 1:
            block_reasons.append(
                "different pack size: " + " vs ".join(present_packs))

        # --- differences / evidence (display only, never merged) ---------
        differences = list(block_reasons)
        rates = _distinct([r["unit_rate"] for r in rows])
        if len(rates) > 1:
            differences.append(
                "rates differ (preserved per row): "
                + ", ".join(str(r) for r in rates))
        pmis = _distinct([r["pmis_reference"] for r in rows if r["pmis_reference"]])
        if len(pmis) > 1:
            differences.append(
                f"{len(pmis)} distinct PMIS references — not a distinguishing "
                "factor")
        codes = _distinct([r["service_code"] for r in rows if r["service_code"]])
        if len(codes) > 1:
            differences.append("codes differ: " + ", ".join(codes))
        for fname, label in (("strength", "strength"),
                             ("form", "formulation"), ("unit", "unit")):
            if missing[fname]:
                differences.append(
                    f"{label} missing on {missing[fname]} of {len(rows)} rows "
                    "(raises review requirement)")

        if block_reasons:
            confidence = "blocked"
        elif any(missing.values()):
            confidence = "review"
        else:
            confidence = "high"

        groups.append({
            "candidate_id": _group_id(dept, section, base),
            "department": dept,
            "payer_group": section,
            "base_name": base,
            "normalized_name": idents[0]["normalized_name"],
            "confidence": confidence,
            "mergeable": confidence != "blocked",
            "block_reasons": block_reasons,
            "missing": {k: v for k, v in missing.items() if v},
            "differences": differences,
            "evidence": {
                "matched_on": ["exact normalized name within same department "
                               "and payer group"],
                "strengths_present": present_strength,
                "forms_present": present_forms,
                "units_present": present_units,
                "packs_present": present_packs,
                "distinct_pmis": len(pmis),
                "distinct_hsn": len(_distinct(
                    [r["hsn"] for r in rows if r["hsn"]])),
                "distinct_codes": codes,
                "rate_difference": len(rates) > 1,
            },
            "rows": rows,
            "row_count": len(rows),
        })

    stats["groups_total"] = len(groups)
    stats["rows_in_groups"] = sum(g["row_count"] for g in groups)
    stats["groups_high"] = sum(1 for g in groups if g["confidence"] == "high")
    stats["groups_review"] = sum(1 for g in groups if g["confidence"] == "review")
    stats["groups_blocked"] = sum(1 for g in groups if g["confidence"] == "blocked")

    composites = decompose_composites(extraction)
    stats["composites"] = len(composites)
    return {"stats": stats, "groups": groups, "composites": composites}


def find_group(analysis: dict, candidate_id: str) -> Optional[dict]:
    for g in analysis["groups"]:
        if g["candidate_id"] == candidate_id:
            return g
    return None


# ---------------------------------------------------------------------------
# Merging (human-approved only; source rows are never modified)
# ---------------------------------------------------------------------------

def build_merged(group: dict, at: str, by: str = "user",
                 previous: Optional[dict] = None) -> dict:
    """Merged result for an approved group — a SEPARATE object linked to
    every source row. Quantities/amounts summed exactly (Decimal/paise);
    original rates and per-row amounts retained; differing rates flagged.
    """
    qty_total = Decimal("0")
    qty_partial = False
    amount_paise = 0
    amount_partial = False
    for r in group["rows"]:
        if r.get("qty") not in (None, ""):
            qty_total += Decimal(str(r["qty"]))
        else:
            qty_partial = True
        if r.get("amount") not in (None, ""):
            amount_paise += to_paise(parse_money(str(r["amount"])))
        else:
            amount_partial = True
    rates = []
    for r in group["rows"]:
        rates.append({
            "sl_no": r["sl_no"],
            "source_page": r["source_page"],
            "unit_rate": (money_str(parse_money(str(r["unit_rate"])))
                          if r.get("unit_rate") not in (None, "") else None),
            "amount": (money_str(parse_money(str(r["amount"])))
                       if r.get("amount") not in (None, "") else None),
        })
    distinct_rates = _distinct([x["unit_rate"] for x in rates])
    units = _distinct([r["unit"] for r in group["rows"] if r.get("unit")])
    merged = {
        "candidate_id": group["candidate_id"],
        "department": group["department"],
        "payer_group": group["payer_group"],
        "base_name": group["base_name"],
        "row_count": group["row_count"],
        "source_rows": group["rows"],          # full links to originals
        "qty_total": str(qty_total),
        "qty_partial": qty_partial,
        "amount_total": money_str(
            Decimal(amount_paise) / Decimal(100)),
        "amount_partial": amount_partial,
        "unit": units[0] if len(units) == 1 else None,
        "rates": rates,                        # every original rate retained
        "rate_difference": len([d for d in distinct_rates if d is not None]) > 1,
        "confidence": group["confidence"],
        "created_at": (previous or {}).get("created_at") or at,
        "created_by": (previous or {}).get("created_by") or by,
        "approved_at": at,
        "approved_by": by,
        "note": ("code decomposition only — no financial split; source rows "
                 "unchanged, extraction totals untouched"),
    }
    return merged


def validate_decisions(extraction: Optional[dict], decisions: list) -> list:
    """Re-validate stored decision records against the extraction at save
    time. Approved+active decisions must still be mergeable — anything the
    rules no longer allow fails the save loudly (never silently dropped or
    re-applied)."""
    from .models import DuplicateReviewDecision
    out = []
    analysis = analyze(extraction) if extraction else None
    for d in decisions:
        if not isinstance(d, dict):
            raise ValueError("duplicate_decisions entries must be objects")
        rec = d if isinstance(d, DuplicateReviewDecision) else \
            DuplicateReviewDecision(**d)
        if rec.decision == "approved" and rec.status != "undone":
            if analysis is None:
                raise ValueError(
                    f"approved merge {rec.candidate_id} requires the "
                    "extraction snapshot")
            group = find_group(analysis, rec.candidate_id)
            if group is None:
                raise ValueError(
                    f"approved merge {rec.candidate_id} does not match any "
                    "candidate in this extraction")
            if not group["mergeable"]:
                raise ValueError(
                    f"approved merge {rec.candidate_id} violates identity "
                    "safeguards: " + "; ".join(group["block_reasons"]))
            # recompute deterministically; preserve original approval stamps
            rec.merged = build_merged(
                group, at=rec.decided_at or "", by=rec.decided_by,
                previous=rec.merged)
        out.append(rec)
    return out


# ---------------------------------------------------------------------------
# Composite `+` code/reference decomposition (display only — never financial)
# ---------------------------------------------------------------------------

def decompose_composites(extraction: dict) -> list:
    """Single billed lines that carry multiple codes/references.

    Two real patterns exist in the five bills:
      * ``NAME ++ ( HSN:… ) (PMIS… )`` — a reference separator (``++``);
      * ``CODE A + CODE B (ref)`` — two references joined by a single plus.

    The original row (qty / rate / amount) is echoed untouched and
    ``financial_split`` is always False: decomposition extracts references
    for display, it never creates or duplicates financial line items.
    """
    out = []
    departments = extraction.get("departments") or []
    for dept_idx, dept in enumerate(departments):
        for item_idx, item in enumerate(dept.get("items") or []):
            desc = item.get("description_raw") or ""
            code = item.get("service_code") or ""
            parts = None
            kind = None
            if "++" in desc:
                kind = "reference_separator"
                name_part = desc.split("++", 1)[0].strip()
                parts = [name_part] if name_part else []
            elif "+" in desc or "+" in code:
                kind = "multi_reference_line"
                segments = [p.strip() for p in re.split(r"\+", desc)
                            if p.strip()] if "+" in desc else []
                code_segments = [p.strip() for p in re.split(r"\+", code)
                                 if p.strip()] if "+" in code else []
                parts = segments or code_segments
                if code_segments and segments:
                    parts = segments + [c for c in code_segments
                                        if c not in segments]
            if not parts:
                continue
            # trailing "(123456 )" style item references belong to the
            # reference list, not to the decomposed name text
            extra_refs = []
            cleaned = []
            for p in parts:
                m = re.search(r"\((\d+)\s*\)$", p)
                if m:
                    extra_refs.append(m.group(1))
                    p = p[:m.start()].strip()
                if p:
                    cleaned.append(p)
            parts = cleaned or parts
            refs = [x for x in [code, item.get("hsn") or "",
                                item.get("pmis_reference") or ""
                                ] + extra_refs if x]
            out.append({
                "dept_index": dept_idx,
                "item_index": item_idx,
                "kind": kind,
                "department": item.get("department") or "",
                "section": item.get("section") or "",
                "sl_no": item.get("sl_no") or "",
                "source_page": item.get("source_page"),
                "original_description": desc,
                "service_code": code,
                "code_parts": parts,
                "references": refs,
                # echoed for audit only — never re-aggregated:
                "qty": item.get("qty"),
                "amount": item.get("amount"),
                "financial_split": False,
                "note": "code/reference decomposition only — the original "
                        "billed row keeps its single qty and amount",
            })
    return out
