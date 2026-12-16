"""Bill sheet engine — the CGHS portal "Load Into Bill" compute.

``POST /api/bill/compute`` resolves every sheet row against APPROVED
sources only, in this order:

1. the row's own user-entered rate (``rate_override`` — an explicit
   action on the sheet, never a default),
2. an approved override (``overrides.effective_override``),
3. the scheme's Local Rates book — positive rate → FIXED; zero →
   PASS-THROUGH to the row's own portal (source) rate,
4. the scheme catalogue — the row's portal rate is used as the source
   rate (the catalogue's base-rate column is unconfirmed in production:
   ``rates.BASE_RATE_COLUMN`` is None, so no single list rate exists to
   invent) and the three printed reference rates are attached for review,
5. nothing → ``CODE NOT FOUND`` with OCR-variant CANDIDATES only —
   candidates are never auto-applied and a missing name/rate is never
   invented.

Money is Decimal end-to-end (``money.parse_money`` / ``quantize_paise``);
this module never rounds with floats. Statuses: OK, CODE NOT FOUND,
RATE PENDING, INVALID QTY, INVALID RATE, AMOUNT MISMATCH.

Deliberate deviations from HFOS (bug guards, not feature drift): a
non-positive adjustment factor is flagged INVALID QTY instead of
silently computing a zero/negative amount.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Optional

from . import local_rates, overrides
from .local_rates import LocalRateError
from .money import (money_str, number_to_words, parse_money,
                    quantize_paise)
from .rates import _rates_of

__all__ = [
    "compute_rows", "compute_row", "generate_ocr_variants",
    "normalize_adj_factor",
    "STATUS_OK", "STATUS_NOT_FOUND", "STATUS_RATE_PENDING",
    "STATUS_INVALID_QTY", "STATUS_INVALID_RATE", "STATUS_MISMATCH",
]

STATUS_OK = "OK"
STATUS_NOT_FOUND = "CODE NOT FOUND"
STATUS_RATE_PENDING = "RATE PENDING"
STATUS_INVALID_QTY = "INVALID QTY"
STATUS_INVALID_RATE = "INVALID RATE"
STATUS_MISMATCH = "AMOUNT MISMATCH"

# HFOS OCR_SUBSTITUTIONS — ambiguous look-alikes only. Used to propose
# CANDIDATES for an unknown code; never applied automatically.
OCR_SUBSTITUTIONS: list = [
    ("O", "0"), ("0", "O"), ("I", "1"), ("1", "I"), ("L", "1"),
    ("S", "5"), ("5", "S"), ("B", "8"), ("8", "B"), ("Z", "2"),
    ("2", "Z"),
]

_MISMATCH_TOLERANCE = Decimal("0.009")   # sub-paise: equal after quantize


def generate_ocr_variants(code: str) -> list:
    """Single-substitution variants of ``code`` (HFOS generateOcrVariants).

    Every occurrence of the ``from`` glyph is replaced (JS ``split/join``
    semantics); the original code itself is never re-proposed.
    """
    base = str(code or "")
    variants: dict = {}
    for src, dst in OCR_SUBSTITUTIONS:
        if src not in base:
            continue
        variant = base.replace(src, dst)
        if variant and variant != base:
            variants.setdefault(variant, None)
    return list(variants)


def normalize_adj_factor(raw) -> Decimal:
    """HFOS ``normalizeAdjFactor``: ``'100%'``→1, ``'50%'``→0.5, a number
    greater than 1 is read as a whole percent (``'50'``→0.5), anything
    empty/unparseable → 1."""
    if raw is None:
        return Decimal("1")
    s = str(raw).strip().replace(",", "")
    if not s:
        return Decimal("1")
    if s.endswith("%"):
        try:
            return Decimal(s[:-1]) / Decimal(100)
        except InvalidOperation:
            return Decimal("1")
    try:
        value = Decimal(s)
    except InvalidOperation:
        return Decimal("1")
    if value > 1:
        return value / Decimal(100)
    return value


def _parse_opt(raw) -> Optional[Decimal]:
    """Parse a money-ish cell to Decimal; None when absent/unparseable."""
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return parse_money(str(raw))
    except ValueError:
        return None


def _resolve(scheme: str, code: str, portal_rate: Optional[Decimal],
             rate_override: Optional[Decimal], catalogue) -> dict:
    """Resolve one code against approved sources (see module docstring).

    Returns ``kind`` in ``{"resolved", "rate_pending", "not_found"}``
    plus ``particular``, ``rate``, ``source``, ``reference_rates``,
    ``note`` and ``deactivated_local``.
    """
    out = {
        "kind": "not_found",     # resolved | rate_pending | not_found
        "found": False,          # an approved record exists for the code
        "particular": "",
        "rate": None,
        "source": None,
        "reference_rates": None,
        "note": "",
        "deactivated_local": False,
    }
    if not code:
        return out

    rec = None
    if catalogue is not None:
        try:
            rec = catalogue.get(code)
        except (KeyError, AttributeError):
            rec = None

    ovr = overrides.effective_override(scheme, code)

    entry = None
    try:
        entry = local_rates.get_entry(scheme, code)
    except LocalRateError:
        entry = None
    if entry is not None and entry.get("status") != "active":
        out["deactivated_local"] = True
        entry = None

    if rec is None and ovr is None and entry is None:
        return out                                    # nothing approved
    out["found"] = True

    particular = ""
    if ovr and str(ovr.get("description") or "").strip():
        particular = str(ovr["description"]).strip()
    elif rec is not None:
        particular = str(rec.description or "").strip()
    elif entry is not None:
        particular = str(entry.get("description") or "").strip()
    reference_rates = _rates_of(rec) if rec is not None else None

    out.update(kind="resolved", particular=particular,
               reference_rates=reference_rates)

    if rate_override is not None:
        out["rate"] = rate_override
        out["source"] = "user"
        return out
    if ovr is not None:
        ovr_rate = _parse_opt(ovr.get("override_rate"))
        if ovr_rate is not None:
            out["rate"] = ovr_rate
            out["source"] = "override"
            return out
    if entry is not None:
        entry_rate = _parse_opt(entry.get("rate"))
        if entry_rate is not None and entry_rate > 0:
            out["rate"] = entry_rate
            out["source"] = "local_fixed"
            return out
    if portal_rate is not None:
        out["rate"] = portal_rate
        if entry is not None:                          # local rate 0 → pass
            out["source"] = "local_passthrough"
            out["note"] = ("Local Rates pass-through — the source "
                           "(portal) rate on this row is applied")
        else:
            out["source"] = "portal_source"
            if rec is not None:
                out["note"] = ("catalogue base-rate column unconfirmed — "
                               "the source (portal) rate on this row is "
                               "used; the printed reference rates are "
                               "shown for review")
        return out

    # Found a name but no rate anywhere approved.
    out["kind"] = "rate_pending"
    if rec is not None:
        out["note"] = ("catalogue code with no rate on this row — the "
                       "base-rate column is unconfirmed; add the portal "
                       "rate or a Local Rate")
    elif entry is not None:
        out["note"] = ("Local Rates pass-through code with no portal "
                       "rate on this row")
    else:
        out["note"] = "approved override without a usable rate"
    return out


def compute_row(row: dict, *, index: int, scheme: str,
                catalogue) -> dict:
    """Resolve + price one sheet row (Decimal only, statuses in module
    docstring). ``row`` carries the sheet's own evidence: code, qty,
    adj_factor, rate/amount (portal), rate_override (user edit)."""
    code = str(row.get("code") or "").strip()
    qty_raw = row.get("qty")
    adj_raw = row.get("adj_factor")
    portal_rate = _parse_opt(row.get("rate"))
    portal_amount = _parse_opt(row.get("amount"))
    rate_override_raw = row.get("rate_override")
    rate_override = _parse_opt(rate_override_raw)
    # A rate the user typed but that does not parse must never be
    # silently ignored in favour of another source.
    override_invalid = (rate_override_raw is not None
                        and str(rate_override_raw).strip() != ""
                        and rate_override is None)

    issues: list = []
    candidates: list = []

    resolved = _resolve(scheme, code, portal_rate, rate_override, catalogue)
    if resolved["deactivated_local"]:
        issues.append("a Local Rates entry for this code exists but is "
                      "deactivated — it does not apply")

    status = STATUS_OK
    amount: Optional[Decimal] = None
    bill_qty: Optional[Decimal] = None
    note = resolved["note"]

    if not code:
        status = STATUS_NOT_FOUND
        issues.append("code is empty")
    elif resolved["kind"] == "not_found":
        status = STATUS_NOT_FOUND
        issues.append("code not found in the approved sources")
        for variant in generate_ocr_variants(code):
            cand = _resolve(scheme, variant, None, None, catalogue)
            if cand["found"]:
                candidates.append({
                    "code": variant,
                    "particular": cand["particular"],
                    "rate": (money_str(cand["rate"])
                             if cand["rate"] is not None else None),
                    "source": cand["source"],
                    "reference_rates": cand["reference_rates"],
                })
            if len(candidates) >= 10:
                break
        if candidates:
            issues.append("did you mean: "
                          + ", ".join(c["code"] for c in candidates)
                          + " ? (candidates only — never applied "
                            "automatically)")
        if resolved["deactivated_local"] and not candidates:
            issues.append("the code exists in Local Rates but is "
                          "deactivated")
    else:
        # qty / adjustment factor
        qty = _parse_opt(qty_raw)
        adj = normalize_adj_factor(adj_raw)
        if qty is None or qty <= 0:
            status = STATUS_INVALID_QTY
            issues.append("quantity must be a positive number")
        elif adj <= 0:
            status = STATUS_INVALID_QTY
            issues.append("adjustment factor must be positive")
        else:
            bill_qty = quantize_paise(qty * adj)
            if override_invalid:
                status = STATUS_INVALID_RATE
                issues.append("rate override is not a valid amount")
            elif resolved["kind"] == "rate_pending" or \
                    resolved["rate"] is None:
                status = STATUS_RATE_PENDING
                issues.append(note or "no approved rate is available")
            else:
                amount = quantize_paise(resolved["rate"] * bill_qty)
                if portal_amount is not None and \
                        abs(amount - portal_amount) > _MISMATCH_TOLERANCE:
                    status = STATUS_MISMATCH
                    issues.append(
                        f"portal total {money_str(portal_amount)} ≠ "
                        f"computed {money_str(amount)} "
                        f"({money_str(resolved['rate'])} × "
                        f"{bill_qty})")

    return {
        "index": index,
        "code": code,
        "particular": resolved["particular"],
        "rate": (money_str(resolved["rate"])
                 if resolved["rate"] is not None else None),
        "rate_source": resolved["source"],
        "reference_rates": resolved["reference_rates"],
        "qty": "" if qty_raw is None else str(qty_raw),
        "adj_factor": "" if adj_raw is None else str(adj_raw),
        "bill_qty": (money_str(bill_qty)
                     if bill_qty is not None else None),
        "amount": money_str(amount) if amount is not None else None,
        "portal_rate": (money_str(portal_rate)
                        if portal_rate is not None else None),
        "portal_amount": (money_str(portal_amount)
                          if portal_amount is not None else None),
        "status": status,
        "issues": issues,
        "candidates": candidates,
        "note": note,
    }


def compute_rows(rows: list, *, scheme: str, catalogue) -> dict:
    """Compute a whole sheet: per-row results + counts + totals + the
    amount in words (``money.number_to_words`` — formatting only)."""
    if not isinstance(rows, list):
        raise TypeError("rows must be a list")
    out_rows = [compute_row(r if isinstance(r, dict) else {}, index=i,
                            scheme=scheme, catalogue=catalogue)
                for i, r in enumerate(rows)]
    # Duplicate code detection (HFOS handleDuplicateCodeEntry): HFOS MERGES
    # the quantities into one row at Load-Into-Bill time — this engine never
    # merges silently. Every repeated code keeps its own row (and its own
    # price); the repeat is flagged as an issue instead.
    first_seen: dict = {}
    for r in out_rows:
        key = str(r.get("code") or "").strip()
        if not key:
            continue
        if key in first_seen:
            r["issues"] = list(r.get("issues") or []) + [
                f"duplicate code — already used at row "
                f"{first_seen[key] + 1}; rows stay separate and both are "
                "priced (never merged silently)"]
        else:
            first_seen[key] = r["index"]
    counts = {
        "ok": 0, "code_not_found": 0, "rate_pending": 0,
        "invalid_qty": 0, "invalid_rate": 0, "amount_mismatch": 0,
    }
    total = Decimal("0")
    priced = 0
    issues: list = []
    for r in out_rows:
        key = {
            STATUS_OK: "ok",
            STATUS_NOT_FOUND: "code_not_found",
            STATUS_RATE_PENDING: "rate_pending",
            STATUS_INVALID_QTY: "invalid_qty",
            STATUS_INVALID_RATE: "invalid_rate",
            STATUS_MISMATCH: "amount_mismatch",
        }[r["status"]]
        counts[key] += 1
        if r["amount"] is not None:
            total += parse_money(r["amount"])
            priced += 1
        if r["status"] != STATUS_OK or r["issues"]:
            issues.append({"index": r["index"], "code": r["code"],
                           "status": r["status"], "issues": r["issues"]})
    total_q = quantize_paise(total)
    return {
        "scheme": scheme,
        "rows": out_rows,
        "counts": counts,
        "totals": {
            "amount": money_str(total_q),
            "priced_rows": priced,
            "rows": len(out_rows),
        },
        "total_words": number_to_words(total_q),
        "issues": issues,
    }
