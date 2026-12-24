"""Compatibility bridge for the user's supplied root ``app.py`` API schema.

The original root ``app.py`` spoke a flat, plaintext-SQLite claim format
(``bill``, ``name``, ``ip``, ``ward``, ``total``, ``rev``, ``data``).
This module maps that shape onto the secure, encrypted ``ClaimDocument``
schema used by GovClaim Studio so root-app clients keep working WITHOUT
introducing a second database or weakening quantity validation.
"""
from __future__ import annotations

from typing import Any

__all__ = ["is_legacy_payload", "normalize_legacy_payload",
           "legacy_list_entry", "legacy_claim_record"]

_WARD_MAP = {
    "general": "general", "general ward": "general",
    "semi": "semi", "semi private": "semi", "semi-private": "semi",
    "semi private ward": "semi", "private": "private", "private ward": "private",
}


def is_legacy_payload(payload: dict) -> bool:
    """True for the flat root-app schema (nested generic ``data`` blob)."""
    return isinstance(payload, dict) and (
        isinstance(payload.get("data"), dict) and
        not any(k in payload for k in
                ("extraction", "patient", "finance", "portal_raw", "code_rows"))
        and not isinstance(payload.get("bill"), dict)
    )


def _normalize_ward(value: Any) -> str:
    text = str(value or "semi").strip().lower()
    return _WARD_MAP.get(text, "semi")


def _validate_legacy_items(data: Any) -> None:
    """Apply the exact same strict quantity rule to legacy item payloads."""
    from .qty import QuantityValidationError, parse_payable_qty
    from .rates import classify_item

    if not isinstance(data, dict):
        return
    items = data.get("items")
    if not isinstance(items, list):
        return
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        if classify_item(item)["category"] != "Procedure":
            continue
        try:
            parse_payable_qty(item.get("qty"))
        except QuantityValidationError as exc:
            raise ValueError(
                f"Procedure line SL {item.get('sl_no') or idx}: {exc}") from exc


def normalize_legacy_payload(payload: dict) -> dict:
    """Translate a root-``app.py`` claim POST body into the secure schema."""
    out = dict(payload)
    data = payload.get("data")
    if data is None:
        return out
    if not isinstance(data, dict):
        raise ValueError("legacy claim 'data' must be a JSON object")
    _validate_legacy_items(data)

    scheme = payload.get("scheme", "cghs")
    out["scheme"] = scheme
    out["ward_category"] = _normalize_ward(
        payload.get("ward") or data.get("ward") or "semi")
    out["patient"] = {
        "patient_name": str(payload.get("name") or data.get("name") or ""),
        "ip_number": str(payload.get("ip") or data.get("ip") or ""),
    }
    out["bill"] = {
        "bill_number": str(payload.get("bill") or data.get("bill") or ""),
    }
    if payload.get("total") not in (None, ""):
        out["finance"] = {"total_payable": str(payload["total"])}
    # Preserve the original generic payload byte-for-byte as evidence inside
    # the encrypted claim document — nothing is discarded.
    out["extraction"] = {"legacy_data": data, "departments": []}
    out.pop("data", None)
    out.pop("ward", None)
    out.pop("name", None)
    out.pop("ip", None)
    out.pop("total", None)
    # Note: out["bill"] is the secure HospitalBillInfo object set above —
    # deliberately NOT popped.
    return out


def legacy_list_entry(claim: dict, rev: int) -> dict:
    """Root-``app.py`` compatible summary row from a secure claim dict."""
    patient = claim.get("patient") or {}
    bill = claim.get("bill") or {}
    finance = claim.get("finance") or {}
    extraction = claim.get("extraction") or {}
    legacy = extraction.get("legacy_data") or {}
    return {
        "id": claim.get("claim_id") or claim.get("id"),
        "at": claim.get("updated_at") or claim.get("at"),
        "scheme": claim.get("scheme"),
        "bill": (claim.get("bill_number") or bill.get("bill_number")
                 or legacy.get("bill") or ""),
        "name": (claim.get("patient_name")
                 or patient.get("patient_name") or legacy.get("name") or ""),
        "ip": patient.get("ip_number") or legacy.get("ip") or "",
        "ward": claim.get("ward_category") or "",
        "total": finance.get("total_payable"),
        "rev": rev,
    }


def legacy_claim_record(claim: dict, rev: int) -> dict:
    """Root-``app.py`` compatible ``GET /api/claims/<id>`` response."""
    return {**legacy_list_entry(claim, rev), "data": claim}
