"""Phase 9.5 — Approved Master Rate Overrides (Section A).

Operator-approved adjustments to catalogue rates, stored as a SEPARATE
override layer. The master catalogue file is NEVER modified: every
override record keeps a snapshot of the original catalogue value(s) plus
a complete change history (add / edit / approve / revoke with reason,
user and timestamp).

Hard rules:

* Admin Mode (an active session token) is required to add, edit,
  approve or revoke — the server enforces it; this module records the
  acting user for the audit trail.
* NO automatic increases exist: nothing in this module computes a 5%,
  ±5% or any blanket adjustment. Rates are only ever what the operator
  typed, verified against the original.
* The ward multiplier rules are untouched (General ×1.10, Semi-Private
  ×1.00, Private ×1.15 — procedure-only labels from Phase 5).
* Railway overrides live in their own list — they never read or write
  the CGHS override list or either catalogue file.
"""
from __future__ import annotations

import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .money import parse_money, money_str

__all__ = [
    "OverrideError", "overrides_file", "list_overrides", "get_override",
    "add_override", "edit_override", "approve_override", "revoke_override",
    "effective_override", "ORIGINAL_RATE_FIELDS",
]

SCHEMES = ("cghs", "railway")
# The three catalogue rate columns of the CGHS master rate sheet.
ORIGINAL_RATE_FIELDS = ("rate_non_nabh", "rate_nabh", "rate_super_speciality")
STATUSES = ("pending", "approved", "revoked")


class OverrideError(ValueError):
    """Invalid override payload or illegal state transition."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def overrides_file() -> Path:
    env = os.environ.get("GOVCLAIM_OVERRIDES_PATH")
    if env:
        return Path(env)
    from .paths import is_frozen, resource_root, user_data_dir
    if is_frozen():
        return user_data_dir() / "rate_overrides.json"
    return resource_root() / "data" / "rate_overrides.json"


def _load() -> dict:
    try:
        data = json.loads(overrides_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        data = {}
    for scheme in SCHEMES:
        if not isinstance(data.get(scheme), list):
            data[scheme] = list(data.get(scheme) or [])
    return data


def _store(data: dict) -> None:
    path = overrides_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(tmp, path)


def _check_scheme(scheme: str) -> str:
    if scheme not in SCHEMES:
        raise OverrideError(f"unknown scheme: {scheme!r}")
    return scheme


def _catalogue_snapshot(scheme: str, code: str) -> tuple[Optional[str], dict]:
    """Original catalogue value(s) for ``code`` — snapshot only, the
    catalogue itself is never written. Railway has no imported master
    catalogue yet, so its original is honestly ``null``."""
    if scheme == "cghs":
        from .catalogue import CGHSRateCatalogue
        cat = CGHSRateCatalogue.load()
        try:
            row = cat.get(code)
        except KeyError:
            raise OverrideError(
                f"code {code!r} not found in the CGHS catalogue — "
                "overrides adjust EXISTING catalogue codes only") from None
        original = {}
        for f in ORIGINAL_RATE_FIELDS:
            try:
                original[f] = money_str(getattr(row, f))
            except Exception:
                original[f] = str(getattr(row, f + "_raw", "") or "") or None
        return str(row.description or ""), original
    # Railway: the master catalogue may not be imported yet. An override
    # can still be recorded, but the original stays null until one is.
    from .catalogue import RailwayRateCatalogue
    path = Path(os.environ.get("GOVCLAIM_RAILWAY_CATALOGUE_PATH")
                or _default_railway_path())
    cat = RailwayRateCatalogue.load_installed(path)
    row = None
    for rec in cat:
        if str(getattr(rec, "code", "") or "").strip().lower() \
                == code.strip().lower():
            row = rec
            break
    desc = str(getattr(row, "description", "") or "")
    original = None
    rates = dict(getattr(row, "rates", {}) or {}) if row is not None else {}
    if rates:
        original = {"rates": rates}
    return desc, original


def _default_railway_path() -> str:
    from .paths import railway_catalogue_file
    return str(railway_catalogue_file())


def _find(data: dict, scheme: str, override_id: str) -> dict:
    for rec in data[scheme]:
        if rec.get("override_id") == override_id:
            return rec
    raise OverrideError(f"override not found: {override_id}")


def list_overrides(scheme: str, q: str = "") -> list:
    """Searchable override table rows (scheme-scoped, newest first)."""
    _check_scheme(scheme)
    rows = [r for r in _load()[scheme]]
    needle = (q or "").strip().lower()
    if needle:
        rows = [r for r in rows
                if needle in str(r.get("code") or "").lower()
                or needle in str(r.get("description") or "").lower()
                or needle in str(r.get("reason") or "").lower()]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return [dict(r) for r in rows]


def get_override(scheme: str, override_id: str) -> dict:
    _check_scheme(scheme)
    return dict(_find(_load(), scheme, override_id))


def add_override(scheme: str, code: str, override_rate, reason,
                 by: str = "admin") -> dict:
    """Create a PENDING override. The original catalogue value is
    snapshotted here and never touched again."""
    _check_scheme(scheme)
    code = str(code or "").strip()
    if not code:
        raise OverrideError("code is required")
    if not str(reason or "").strip():
        raise OverrideError("reason is required for a rate override")
    try:
        rate = money_str(parse_money(str(override_rate)))
    except Exception as exc:
        raise OverrideError(f"invalid override rate: {exc}") from exc
    data = _load()
    for rec in data[scheme]:
        if str(rec.get("code") or "").strip().lower() == code.lower() \
                and rec.get("status") != "revoked":
            raise OverrideError(
                f"an active override for code {code!r} already exists — "
                "edit or revoke it instead")
    desc, original = _catalogue_snapshot(scheme, code)
    now = _now()
    rec = {
        "override_id": "ovr-" + secrets.token_hex(6),
        "scheme": scheme,
        "code": code,
        "description": desc,
        "original_rates": original,        # preserved forever, never lost
        "override_rate": rate,
        "reason": str(reason).strip(),
        "status": "pending",
        "approval_date": None,
        "created_at": now,
        "created_by": by,
        "history": [{
            "action": "add", "at": now, "by": by,
            "override_rate": rate,
            "reason": str(reason).strip(),
            "original_rates": original,
        }],
    }
    data[scheme].append(rec)
    _store(data)
    return dict(rec)


def edit_override(scheme: str, override_id: str, *, override_rate=None,
                  reason=None, by: str = "admin") -> dict:
    """Edit a PENDING (unlocked) override. Approved overrides are
    LOCKED — revoke them first, so approval history stays meaningful."""
    _check_scheme(scheme)
    if not str(reason or "").strip():
        raise OverrideError("reason is required to edit a rate override")
    data = _load()
    rec = _find(data, scheme, override_id)
    if rec.get("status") == "approved":
        raise OverrideError(
            "override is approved and locked — revoke it before editing")
    if rec.get("status") == "revoked":
        raise OverrideError("revoked overrides cannot be edited")
    now = _now()
    changes = {}
    if override_rate is not None:
        try:
            new_rate = money_str(parse_money(str(override_rate)))
        except Exception as exc:
            raise OverrideError(f"invalid override rate: {exc}") from exc
        changes["override_rate"] = {"from": rec.get("override_rate"),
                                    "to": new_rate}
        rec["override_rate"] = new_rate
    if not changes:
        raise OverrideError("nothing to edit")
    rec["reason"] = str(reason).strip()
    rec["history"].append({"action": "edit", "at": now, "by": by,
                           "changes": changes,
                           "reason": str(reason).strip()})
    _store(data)
    return dict(rec)


def approve_override(scheme: str, override_id: str,
                     by: str = "admin") -> dict:
    """Approve a pending override (locks it). Requires Admin Mode at
    the API layer."""
    _check_scheme(scheme)
    data = _load()
    rec = _find(data, scheme, override_id)
    if rec.get("status") == "approved":
        raise OverrideError("override is already approved")
    if rec.get("status") == "revoked":
        raise OverrideError("revoked overrides cannot be approved")
    now = _now()
    rec["status"] = "approved"
    rec["approval_date"] = now
    rec["approved_by"] = by
    rec["history"].append({"action": "approve", "at": now, "by": by})
    _store(data)
    return dict(rec)


def revoke_override(scheme: str, override_id: str, reason,
                    by: str = "admin") -> dict:
    """Revoke an override (approved or pending) with a mandatory reason.
    The record stays for audit — it is never deleted."""
    _check_scheme(scheme)
    if not str(reason or "").strip():
        raise OverrideError("reason is required to revoke an override")
    data = _load()
    rec = _find(data, scheme, override_id)
    if rec.get("status") == "revoked":
        raise OverrideError("override is already revoked")
    now = _now()
    rec["status"] = "revoked"
    rec["revoked_at"] = now
    rec["revoked_by"] = by
    rec["revoke_reason"] = str(reason).strip()
    rec["history"].append({"action": "revoke", "at": now, "by": by,
                           "reason": str(reason).strip()})
    _store(data)
    return dict(rec)


def effective_override(scheme: str, code: str) -> Optional[dict]:
    """The approved override for ``code`` (None when none is approved).
    The returned record always carries ``original_rates`` next to the
    override so a caller can show both values side by side."""
    _check_scheme(scheme)
    needle = str(code or "").strip().lower()
    for rec in _load()[scheme]:
        if rec.get("status") == "approved" \
                and str(rec.get("code") or "").strip().lower() == needle:
            return dict(rec)
    return None
