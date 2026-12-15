"""CGHS portal paste: exact raw retention + conservative parser interface.

Phase 3 inspection finding: **no real CGHS portal sample exists in the
workspace** (Phase 0 blocker, PROJECT_INPUT_AUDIT.md §8). Therefore this
module does NOT invent portal field formats:

* ``raw_text`` is preserved byte-exact — never trimmed, never rewritten.
* The **row parser** is a faithful port of the *existing* UI heuristic
  (``parsePortalText`` from the audited starter HTML) — the workflow the
  user already has, kept as-is. Because it cannot be validated without a
  real sample, every parsed row is marked ``review=True`` /
  ``confidence="low"`` with an explicit note.
* **Scalar field mappings** (patient name, claim number, …) live in a
  registry that is intentionally EMPTY until a real portal sample supplies
  them — see ``FIELD_MAPPINGS`` / ``mapping_status="awaiting_sample"``.
* Every line of the paste is retained with line number, character offset
  and exact raw segment (evidence); lines the heuristic does not recognize
  are kept verbatim in ``unrecognized`` — nothing is ever discarded.

Conflict detection (``detect_conflicts``) compares the portal claim body
against the hospital-bill extraction without merging them: both values are
kept with their sources and the mismatch is flagged for human review.
An extensible ``SCALAR_CONFLICT_PAIRS`` registry (empty until a real
sample) will add field-level pairs later.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Optional

from .money import money_str, parse_money, to_paise

__all__ = [
    "parse_portal", "apply_portal_corrections", "effective_rows",
    "effective_total", "detect_conflicts",
    "FIELD_MAPPINGS", "SCALAR_CONFLICT_PAIRS", "MAPPING_STATUS",
]

# Scalar portal field -> claim field mappings. EMPTY until a real CGHS
# portal paste sample is supplied; no formats are invented here.
FIELD_MAPPINGS: dict = {}
MAPPING_STATUS = "awaiting_sample"

# Pairs of (portal field, hospital claim path) to compare once mappings
# exist. Empty until a real sample supplies portal field names.
SCALAR_CONFLICT_PAIRS: list = []

_MONEY_CELL = re.compile(r"^-?[\d,]+(?:\.\d{1,2})?$")
_HEADER_DESC = re.compile(r"description|service name|procedure|item name", re.I)
_HEADER_AMT = re.compile(r"amount|rate|qty|quantity", re.I)
_COL_CODE = re.compile(r"code|id|sl\.?\s*no", re.I)
_COL_DESC = re.compile(r"description|service name|procedure|item name", re.I)
_COL_QTY = re.compile(r"qty|quantity", re.I)
_COL_RATE = re.compile(r"rate|tariff", re.I)
_COL_AMT = re.compile(r"amount|total", re.I)
_COL_ADJ = re.compile(r"adj|adjust", re.I)

_ROW_NOTE = ("heuristic candidate row — unvalidated (no real CGHS portal "
             "sample available); review before production use")


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def _split_cells(line: str) -> list:
    """HFOS ``splitLine``: tabs, else 2+ spaces, else pipes."""
    if "\t" in line:
        return line.split("\t")
    if re.search(r"\s{2,}", line):
        return re.split(r"\s{2,}", line)
    if "|" in line:
        return line.split("|")
    return [line]


# HFOS `looksLikeCode()` — gate for the positional (no-header) row shapes:
# e.g. "SYN001", "SR-12", "12A"; never a bare number or an amount.
_CODE_LIKE = re.compile(r"^[A-Za-z]{1,8}[\-\.]?\d{1,8}[A-Za-z0-9]*$")


def looks_like_code(token) -> bool:
    return bool(_CODE_LIKE.match(str(token or "").strip()))


def _clean_money(text: str) -> Optional[Decimal]:
    cleaned = re.sub(r"[₹,\s]", "", text)
    if cleaned in ("", "-", "."):
        return Decimal("0") if cleaned == "" else None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def parse_portal(raw: str) -> dict:
    """Parse pasted portal text into an evidenced, non-destructive structure.

    Returns kwargs suitable for ``PortalClaimPaste``:
    rows, row_count, unparsed_lines, parse_status, lines, fields,
    unrecognized, corrections, row_total, mapping_status.
    """
    if not isinstance(raw, str):
        raise TypeError("portal raw text must be a string")

    # --- original lines with exact offsets (evidence; nothing discarded) ---
    segments = raw.split("\n")
    if raw.endswith("\n"):
        segments = segments[:-1]          # trailing "" is not a line
    lines: list = []
    offset = 0
    for n, seg in enumerate(segments, start=1):
        clean = seg.replace("\r", "")
        lines.append({
            "n": n,
            "offset": offset,
            "length": len(seg),
            "raw_segment": seg,           # exact slice of raw_text
            "text": clean,
            "status": "blank" if not clean.strip() else "unrecognized",
            "row_index": None,
        })
        offset += len(seg) + 1            # +1 for the "\n"

    # --- parsed view (mirrors the existing JS heuristic exactly) ----------
    view = [(i, ln["text"].strip())
            for i, ln in enumerate(lines) if ln["text"].strip()]
    matrix = [_split_cells(t) for _, t in view]

    header_pos = -1
    for idx, row in enumerate(matrix):
        if any(_HEADER_DESC.search(c) for c in row) and \
                any(_HEADER_AMT.search(c) for c in row):
            header_pos = idx
            break

    cols = {"code": -1, "description": -1, "qty": -1, "rate": -1,
            "amount": -1, "adj": -1}
    start = 0
    if header_pos >= 0:
        h = [c.lower() for c in matrix[header_pos]]
        cols["code"] = next((i for i, c in enumerate(h) if _COL_CODE.search(c)), -1)
        cols["description"] = next(
            (i for i, c in enumerate(h) if _COL_DESC.search(c)), -1)
        cols["qty"] = next((i for i, c in enumerate(h) if _COL_QTY.search(c)), -1)
        cols["rate"] = next((i for i, c in enumerate(h) if _COL_RATE.search(c)), -1)
        cols["amount"] = next((i for i, c in enumerate(h) if _COL_AMT.search(c)), -1)
        cols["adj"] = next((i for i, c in enumerate(h) if _COL_ADJ.search(c)), -1)
        start = header_pos + 1
        lines[view[header_pos][0]]["status"] = "header"

    rows: list = []
    consumed_view_idx: set = set()
    for vi in range(start, len(matrix)):
        cells = matrix[vi]
        if len(cells) < 2:
            continue

        def get(idx, fallback=""):
            return cells[idx].strip() if 0 <= idx < len(cells) else fallback

        # --- HFOS positional layouts (apply ONLY when no header was found) --
        # >=9 cells → {code:1, cost:3, qty:5, adj:7, total:8};
        # exactly 5 cells → {code:0, cost:1, qty:2, adj:3, total:4}.
        # The code cell must look like a code (HFOS final gate); any other
        # shape keeps the legacy headerless fallback below untouched.
        if header_pos < 0:
            shape = None
            if len(cells) >= 9 and looks_like_code(cells[1]):
                shape = (1, 3, 5, 7, 8, "9-column portal paste")
            elif len(cells) == 5 and looks_like_code(cells[0]):
                shape = (0, 1, 2, 3, 4, "5-column paste")
            if shape:
                ci, ri, qi, ai, ti, layout = shape
                amount_raw = cells[ti].strip()
                amount_dec = _clean_money(amount_raw)
                if amount_dec is not None:
                    orig_i = view[vi][0]
                    ln = lines[orig_i]
                    ln["status"] = "row"
                    ln["row_index"] = len(rows)
                    consumed_view_idx.add(vi)
                    rows.append({
                        "code": cells[ci].strip(),
                        # The paste carries no particular for positional
                        # layouts — it is resolved from the code at bill
                        # time (HFOS masterRateOf), never invented here.
                        "description": "",
                        "qty": cells[qi].strip(),
                        "rate": cells[ri].strip(),
                        "adj_factor": cells[ai].strip(),
                        "amount_raw": amount_raw,
                        "amount": float(amount_dec),
                        "line": ln["n"],
                        "source_text": ln["text"],
                        "confidence": "low",
                        "review": True,
                        "note": (f"positional layout ({layout}) — particular "
                                 "resolved from the code at bill time"),
                    })
                    continue

        numeric = [c for c in cells
                   if _MONEY_CELL.match(c.replace("₹", "").replace(" ", ""))]
        if cols["description"] >= 0:
            desc = get(cols["description"])
        else:
            desc = (" ".join(cells[1:-2]).strip()
                    if len(cells) > 1 else cells[0]).strip()
        amount_raw = get(cols["amount"],
                         numeric[-1] if numeric else "")
        amount_dec = _clean_money(amount_raw)
        if not desc or amount_dec is None:
            continue

        orig_i = view[vi][0]
        ln = lines[orig_i]
        ln["status"] = "row"
        ln["row_index"] = len(rows)
        consumed_view_idx.add(vi)
        rows.append({
            "code": get(cols["code"], cells[0]),
            "description": desc,
            "qty": get(cols["qty"], ""),
            "rate": get(cols["rate"], ""),
            "adj_factor": get(cols["adj"], ""),
            "amount_raw": amount_raw,
            "amount": float(amount_dec),
            "line": ln["n"],
            "source_text": ln["text"],
            "confidence": "low",
            "review": True,
            "note": _ROW_NOTE,
        })

    # header line (if any) and unconsumed non-empty lines -> retained
    unrecognized: list = []
    for vi, (orig_i, text) in enumerate(view):
        ln = lines[orig_i]
        if ln["status"] == "header":
            continue
        if vi in consumed_view_idx:
            continue
        unrecognized.append({"n": ln["n"], "offset": ln["offset"], "text": text})

    total: Optional[Decimal] = None
    if rows:
        total = Decimal("0")
        for r in rows:
            total += _clean_money(r["amount_raw"]) or Decimal("0")

    if not raw.strip():
        status = "not_parsed"
    elif rows:
        status = "parsed"
    else:
        status = "no_rows"

    return {
        "rows": rows,
        "row_count": len(rows),
        "unparsed_lines": len(unrecognized),
        "parse_status": status,
        "lines": lines,
        "fields": [],                    # scalar mappings await a real sample
        "unrecognized": unrecognized,
        "corrections": [],
        "row_total": money_str(total) if total is not None else None,
        "mapping_status": MAPPING_STATUS,
    }


# ---------------------------------------------------------------------------
# User corrections (recorded separately; originals never overwritten)
# ---------------------------------------------------------------------------
_TARGET = re.compile(r"^rows\[(\d+)\]\.(code|description|qty|rate|amount)$")


def _apply_to_rows(rows: list, corrections: list):
    """Return ``(effective_rows, stored_entries)`` — ``rows`` itself is
    never mutated; the effective view is a copy used for review/total."""
    eff = [dict(r) for r in rows]
    stored = []
    for c in corrections:
        if not isinstance(c, dict):
            continue
        entry = dict(c)
        target = str(entry.get("target", ""))
        m = _TARGET.match(target)
        applied = False
        if m:
            idx, field = int(m.group(1)), m.group(2)
            if 0 <= idx < len(rows):
                original = rows[idx].get(
                    "amount_raw" if field == "amount" else field)
                # keep the FIRST-seen original across reload/re-save cycles
                entry.setdefault("original", original)
                value = str(entry.get("value", ""))
                if field == "amount":
                    dec = _clean_money(value)
                    if dec is not None:
                        eff[idx]["amount_raw"] = value
                        eff[idx]["amount"] = float(dec)
                        applied = True
                else:
                    eff[idx][field] = value
                    applied = True
            else:
                entry.setdefault("note", "target row not present in this parse")
        else:
            entry.setdefault("note", "unrecognized correction target")
        entry["applied"] = applied
        stored.append(entry)
    return eff, stored


def apply_portal_corrections(parsed: dict, corrections: list) -> dict:
    """Attach validated corrections to the parsed structure.

    Original row values and the original ``row_total`` are NEVER mutated:
    each correction keeps ``original`` (what was parsed) and ``value``
    (the user's correction) with an ``applied`` flag — corrections whose
    target no longer exists in the parse are retained but not applied
    (never discarded). The corrected view is available on demand via
    ``effective_rows`` / ``effective_total``.
    """
    _, stored = _apply_to_rows(parsed.get("rows", []), corrections)
    out = dict(parsed)
    out["rows"] = parsed.get("rows", [])        # originals untouched
    out["row_count"] = len(out["rows"])
    out["corrections"] = stored
    out["row_total"] = parsed.get("row_total")  # original total untouched
    return out


def effective_rows(parsed: dict) -> list:
    """Rows with applied corrections — a review-only copy; the stored
    ``rows``/``row_total`` keep the original parsed values."""
    eff, _ = _apply_to_rows(parsed.get("rows", []),
                            parsed.get("corrections", []) or [])
    return eff


def effective_total(parsed: dict) -> Optional[Decimal]:
    rows = effective_rows(parsed)
    if not rows:
        return None
    total = Decimal("0")
    for r in rows:
        total += _clean_money(r.get("amount_raw", "")) or Decimal("0")
    return total


# ---------------------------------------------------------------------------
# Source conflict detection (both values preserved, never merged)
# ---------------------------------------------------------------------------
def _hospital_service_amount(claim) -> Optional[Decimal]:
    if claim.finance is not None and claim.finance.service_amount is not None:
        return claim.finance.service_amount
    extraction = claim.extraction or {}
    fields = (extraction.get("finance") or {}).get("fields") or {}
    ev = fields.get("service_amount") or {}
    value = ev.get("value")
    if value:
        try:
            return parse_money(str(value))
        except (ValueError, TypeError):
            return None
    return None


def detect_conflicts(claim) -> list:
    """Compare portal claim body vs hospital extraction — flag, never merge.

    A conflict entry keeps BOTH printed/parsed values with their sources.
    A top-level correction whose field is ``source_conflict:<key>`` marks
    the conflict reviewed (resolution preserved with the correction).
    """
    conflicts: list = []
    portal = claim.portal_paste
    if portal is None or not portal.rows:
        return conflicts

    corrections = [c for c in (claim.corrections or []) if isinstance(c, dict)]
    hospital = _hospital_service_amount(claim)
    portal_total = effective_total(portal.__dict__ if hasattr(portal, "__dict__")
                                   else portal)

    def _reviewed(key: str):
        matches = [c for c in corrections
                   if c.get("field") == f"source_conflict:{key}"]
        return matches[-1] if matches else None

    # Pair 1 (available today): portal row total vs hospital service amount
    if hospital is not None and portal_total is not None:
        key = "portal_total_vs_hospital_service"
        if to_paise(portal_total) != to_paise(hospital):
            resolution = _reviewed(key)
            conflicts.append({
                "key": key,
                "label": "Portal claim total vs hospital bill service amount",
                "portal_value": money_str(portal_total),
                "hospital_value": money_str(hospital),
                "portal_source": (
                    f"CGHS portal paste — sum of {portal.row_count} parsed "
                    f"row(s) (heuristic, unvalidated)"),
                "hospital_source": (
                    "Hospital bill extraction — page-2 Service Amount"),
                "status": "reviewed" if resolution else "open",
                "resolution": resolution,
            })

    # Future pairs (registry empty until a real portal sample exists)
    for portal_field, hospital_path in SCALAR_CONFLICT_PAIRS:
        key = f"{portal_field}_vs_{hospital_path}"
        resolution = _reviewed(key)
        conflicts.append({
            "key": key,
            "label": f"Portal field '{portal_field}' vs {hospital_path}",
            "portal_value": None,
            "hospital_value": None,
            "portal_source": f"CGHS portal paste — field '{portal_field}' "
                             "(mapping pending real sample)",
            "hospital_source": hospital_path,
            "status": "open" if not resolution else "reviewed",
            "resolution": resolution,
        })

    return conflicts
