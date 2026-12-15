"""Phase 9.5 — Local Rates code books (Section B).

Hospital-local codes with local rates, kept as a SEPARATE code book per
scheme (CGHS and Railway are never cross-available) and starting EMPTY —
no example code is seeded. The master catalogue and its override layer
are untouched by this module.

Rate semantics (Decimal / integer paise, never floats):

* rate = 0      → PASS-THROUGH: the ORIGINAL source rate and amount are
  preserved and carried forward unchanged (CGHS keeps the portal /
  hospital values with conflicts flagged; Railway uses the hospital-PDF
  source). Calculated amount equals the source amount → difference 0.
* rate > 0      → FIXED: calculated amount = quantity × fixed rate.
  The original source rate/amount are ALWAYS kept alongside the
  calculated amount and their difference — hospital / CGHS amounts are
  never silently overwritten.

Every change (add / edit / deactivate / reactivate) appends to the
entry's change history with reason, user and timestamp. Deactivation
requires an explicit confirmation flag.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

from .money import money_str, parse_money, quantize_paise, to_paise

__all__ = [
    "LocalRateError", "local_rates_file", "list_entries", "get_entry",
    "add_entry", "edit_entry", "set_active", "deactivate_entry",
    "apply_rate", "rate_type_for",
]

SCHEMES = ("cghs", "railway")


class LocalRateError(ValueError):
    """Invalid local-rate payload or scheme boundary violation."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def local_rates_file() -> Path:
    env = os.environ.get("GOVCLAIM_LOCAL_RATES_PATH")
    if env:
        return Path(env)
    from .paths import is_frozen, resource_root, user_data_dir
    if is_frozen():
        return user_data_dir() / "local_rates.json"
    return resource_root() / "data" / "local_rates.json"


def rate_type_for(rate) -> str:
    """0 → pass_through; any positive rate → fixed (string-safe)."""
    value = parse_money(str(rate))
    if value == 0:
        return "pass_through"
    if value < 0:
        raise LocalRateError("local rate cannot be negative")
    return "fixed"


def _load() -> dict:
    try:
        data = json.loads(local_rates_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        data = {}
    for scheme in SCHEMES:
        if not isinstance(data.get(scheme), list):
            data[scheme] = list(data.get(scheme) or [])
    return data


def _store(data: dict) -> None:
    path = local_rates_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(tmp, path)


def _check_scheme(scheme: str) -> str:
    if scheme not in SCHEMES:
        raise LocalRateError(f"unknown scheme: {scheme!r}")
    return scheme


def _find(data: dict, scheme: str, code: str) -> dict:
    needle = str(code or "").strip().lower()
    for rec in data[scheme]:
        if str(rec.get("code") or "").strip().lower() == needle:
            return rec
    raise LocalRateError(f"local code not found in {scheme}: {code!r}")


def list_entries(scheme: str, q: str = "") -> list:
    """Scheme-scoped code book rows with search (code or description)."""
    _check_scheme(scheme)
    rows = [dict(r) for r in _load()[scheme]]
    needle = (q or "").strip().lower()
    if needle:
        rows = [r for r in rows
                if needle in str(r.get("code") or "").lower()
                or needle in str(r.get("description") or "").lower()]
    rows.sort(key=lambda r: str(r.get("code") or "").lower())
    return rows


def get_entry(scheme: str, code: str) -> dict:
    _check_scheme(scheme)
    return dict(_find(_load(), scheme, code))


def add_entry(scheme: str, code: str, description: str, rate,
              reason: str = "", by: str = "user") -> dict:
    """Add a local code. Codes are unique within the scheme (case-
    insensitive) — a CGHS code never collides with, or appears in, the
    Railway book."""
    _check_scheme(scheme)
    code = str(code or "").strip()
    if not code:
        raise LocalRateError("code is required")
    if not str(description or "").strip():
        raise LocalRateError("description is required")
    try:
        rate_str = money_str(parse_money(str(rate)))
        rate_type = rate_type_for(rate_str)
    except LocalRateError:
        raise
    except Exception as exc:
        raise LocalRateError(f"invalid rate: {exc}") from exc
    data = _load()
    if any(str(r.get("code") or "").strip().lower() == code.lower()
           for r in data[scheme]):
        raise LocalRateError(
            f"duplicate local code in {scheme}: {code!r} — codes must "
            "be unique within the scheme")
    now = _now()
    rec = {
        "code": code,
        "description": str(description).strip(),
        "rate": rate_str,
        "rate_type": rate_type,
        "status": "active",
        "created_at": now,
        "updated_at": now,
        "history": [{
            "action": "add", "at": now, "by": by,
            "rate": rate_str, "rate_type": rate_type,
            "reason": str(reason or ""),
        }],
    }
    data[scheme].append(rec)
    _store(data)
    return dict(rec)


def edit_entry(scheme: str, code: str, *, description=None, rate=None,
               reason: str = "", by: str = "user") -> dict:
    """Edit a local code with full change history. The rate type is
    re-derived from the new rate (0 → pass_through)."""
    _check_scheme(scheme)
    if not str(reason or "").strip():
        raise LocalRateError("reason is required to edit a local rate")
    data = _load()
    rec = _find(data, scheme, code)
    changes = {}
    if description is not None:
        new_desc = str(description).strip()
        if not new_desc:
            raise LocalRateError("description cannot be empty")
        if new_desc != rec.get("description"):
            changes["description"] = {"from": rec.get("description"),
                                      "to": new_desc}
            rec["description"] = new_desc
    if rate is not None:
        try:
            new_rate = money_str(parse_money(str(rate)))
            new_type = rate_type_for(new_rate)
        except LocalRateError:
            raise
        except Exception as exc:
            raise LocalRateError(f"invalid rate: {exc}") from exc
        if new_rate != rec.get("rate"):
            changes["rate"] = {"from": rec.get("rate"), "to": new_rate,
                               "rate_type": {"from": rec.get("rate_type"),
                                             "to": new_type}}
            rec["rate"] = new_rate
            rec["rate_type"] = new_type
    if not changes:
        raise LocalRateError("nothing to edit")
    now = _now()
    rec["updated_at"] = now
    rec.setdefault("history", []).append({
        "action": "edit", "at": now, "by": by, "changes": changes,
        "reason": str(reason).strip(),
    })
    _store(data)
    return dict(rec)


def set_active(scheme: str, code: str, active: bool, confirm: bool,
               reason: str = "", by: str = "user") -> dict:
    """Activate / deactivate a local code. Deactivation (and
    reactivation) require ``confirm=True`` — nothing flips silently."""
    _check_scheme(scheme)
    if confirm is not True:
        raise LocalRateError(
            "confirmation required — deactivation must be explicit")
    data = _load()
    rec = _find(data, scheme, code)
    want = "active" if active else "inactive"
    if rec.get("status") == want:
        raise LocalRateError(f"local code {code!r} is already {want}")
    now = _now()
    rec["status"] = want
    rec["updated_at"] = now
    rec.setdefault("history", []).append({
        "action": "deactivate" if not active else "reactivate",
        "at": now, "by": by, "reason": str(reason or ""),
    })
    _store(data)
    return dict(rec)


def deactivate_entry(scheme: str, code: str, confirm: bool,
                     reason: str = "", by: str = "user") -> dict:
    return set_active(scheme, code, False, confirm, reason=reason, by=by)


def apply_rate(scheme: str, code: str, source_rate, qty,
               source_amount=None) -> dict:
    """Apply the local-rate decision for one line item.

    Returns a decision object that ALWAYS carries the original source
    rate and source amount next to the applied rate, the calculated
    amount and the difference — pass-through and fixed alike. Unknown
    codes return ``found: False`` (the caller keeps the source values).
    """
    _check_scheme(scheme)
    data = _load()
    try:
        rec = _find(data, scheme, code)
    except LocalRateError:
        return {"found": False, "scheme": scheme, "code": code,
                "mode": None, "original_source_rate": str(source_rate),
                "original_source_amount":
                    (str(source_amount) if source_amount is not None
                     else None)}
    if rec.get("status") != "active":
        return {"found": True, "active": False, "scheme": scheme,
                "code": code, "mode": None,
                "original_source_rate": str(source_rate),
                "original_source_amount":
                    (str(source_amount) if source_amount is not None
                     else None)}
    rate = parse_money(str(rec["rate"]))
    qty_dec = Decimal(str(qty if qty not in (None, "") else "0"))
    try:
        src_rate = (parse_money(str(source_rate))
                    if source_rate not in (None, "", "—") else None)
    except Exception:
        src_rate = None
    try:
        src_amount = (parse_money(str(source_amount))
                      if source_amount not in (None, "", "—") else None)
    except Exception:
        src_amount = None
    if rate == 0:
        # PASS-THROUGH — source rate and amount preserved unchanged.
        calculated = src_amount
        if calculated is None and src_rate is not None:
            calculated = quantize_paise(src_rate * qty_dec)
        mode = "pass_through"
        applied = src_rate
    else:
        # FIXED — quantity × fixed rate, integer paise.
        calculated = quantize_paise(rate * qty_dec)
        mode = "fixed"
        applied = rate
    difference = None
    if calculated is not None and src_amount is not None:
        difference = money_str(calculated - src_amount)
    return {
        "found": True,
        "active": True,
        "scheme": scheme,
        "code": rec["code"],
        "description": rec.get("description"),
        "mode": mode,
        "local_rate": rec["rate"],
        "applied_rate": (money_str(applied)
                         if applied is not None else None),
        "original_source_rate": (money_str(src_rate)
                                 if src_rate is not None
                                 else str(source_rate)),
        "original_source_amount": (money_str(src_amount)
                                   if src_amount is not None
                                   else (str(source_amount)
                                         if source_amount is not None
                                         else None)),
        "calculated_amount": (money_str(calculated)
                              if calculated is not None else None),
        "difference": difference,
        "qty": str(qty_dec),
    }
