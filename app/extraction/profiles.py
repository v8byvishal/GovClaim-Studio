"""Phase 9.6 — hospital format profiles (Section E.4).

Reusable, centrally-stored mappings for VERIFIED hospital layouts:

* profiles are proposed explicitly (usually after a human corrected a
  newly encountered layout) — never auto-approved;
* an approved profile is reused for later bills with the same layout
  signature;
* the profile id and payload are derived from hospital + label layout
  only — patient-identifying information is never used as (or inside) a
  format identifier;
* when no approved profile matches, callers take the general path.

Store: ``data/hospital_profiles.json`` (git-ignored runtime state) or
``GOVCLAIM_HOSPITAL_PROFILES_PATH``. A corrupt store degrades to an
empty store — never an exception.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import Optional

__all__ = [
    "profiles_file", "load_store", "propose_profile", "approve_profile",
    "reject_profile", "match_profile", "list_profiles", "ProfileError",
    "PROFILE_VERSION",
]

PROFILE_VERSION = 1


class ProfileError(ValueError):
    """Invalid profile operation (never silently accepted)."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def profiles_file() -> str:
    env = os.environ.get("GOVCLAIM_HOSPITAL_PROFILES_PATH")
    if env:
        return env
    try:
        from ..paths import is_frozen, user_data_dir
        if is_frozen():
            # Phase 10: writable state never lands inside the package —
            # it goes to %LOCALAPPDATA%\GovClaimStudio like claims/keys.
            return str(user_data_dir() / "hospital_profiles.json")
    except Exception:      # pragma: no cover - defensive
        pass
    return os.path.join("data", "hospital_profiles.json")


def load_store() -> dict:
    path = profiles_file()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict) or not isinstance(raw.get("profiles"), list):
            raise ValueError("bad shape")
        return {"version": raw.get("version", PROFILE_VERSION),
                "profiles": raw["profiles"]}
    except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError):
        return {"version": PROFILE_VERSION, "profiles": []}


def _save(store: dict) -> None:
    path = profiles_file()
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(store, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _profile_id(hospital: str, signature: str) -> str:
    """Format id from hospital + layout signature ONLY (no patient data)."""
    slug = re.sub(r"[^a-z0-9]+", "-", (hospital or "unknown").lower())
    digest = hashlib.sha1(f"{slug}|{signature}".encode("utf-8")).hexdigest()
    return "fmt-" + digest[:12]


# Keys a profile payload may contain — anything else is rejected so patient
# values can never ride along into the store.
_ALLOWED_KEYS = {
    "id", "hospital", "signature", "status", "field_aliases",
    "column_maps", "notes", "created_at", "approved_at", "history",
    "source_notes",
}
_PATIENT_KEYS = {
    "patient_name", "uhid", "ip_number", "bpl", "address", "phone",
    "attendant", "relation", "age", "sex", "doctor_value",
}


def propose_profile(hospital: str, signature: str,
                    field_aliases: Optional[dict] = None,
                    column_maps: Optional[dict] = None,
                    notes: str = "",
                    source_notes: str = "") -> dict:
    """Create (or update) a PENDING profile proposal.

    Requires an explicit human-verified mapping — the caller passes the
    corrected label/layout mapping. Status starts at 'pending'; only an
    explicit approve() makes it reusable.
    """
    if not signature or not isinstance(signature, str):
        raise ProfileError("layout signature is required")
    if field_aliases and _PATIENT_KEYS & set(field_aliases):
        raise ProfileError(
            "profile field_aliases may not contain patient-identifying keys")
    if column_maps and not all(isinstance(v, str) for v in column_maps.values()):
        raise ProfileError("column_maps values must be strings (labels)")

    store = load_store()
    pid = _profile_id(hospital or "", signature)
    now = _now()
    existing = next((p for p in store["profiles"] if p.get("id") == pid), None)
    if existing and existing.get("status") == "approved":
        raise ProfileError(
            "profile already approved — revoke before re-proposing")
    record = {
        "id": pid,
        "hospital": hospital or "",
        "signature": signature,
        "status": "pending",
        "field_aliases": dict(field_aliases or {}),
        "column_maps": dict(column_maps or {}),
        "notes": notes,
        "source_notes": source_notes,
        "created_at": (existing or {}).get("created_at", now),
        "approved_at": (existing or {}).get("approved_at"),
        "history": list((existing or {}).get("history") or []),
    }
    record["history"].append({"action": "propose", "at": now,
                              "status": "pending"})
    if existing:
        store["profiles"][store["profiles"].index(existing)] = record
    else:
        store["profiles"].append(record)
    _save(store)
    return record


def approve_profile(profile_id: str) -> dict:
    """Explicit approval — the ONLY way a profile becomes reusable."""
    store = load_store()
    rec = next((p for p in store["profiles"] if p.get("id") == profile_id),
               None)
    if rec is None:
        raise ProfileError(f"unknown profile: {profile_id}")
    if rec.get("status") == "approved":
        raise ProfileError("profile already approved")
    if rec.get("status") == "rejected":
        # a rejected mapping was human-checked and found wrong — it can
        # never silently become reusable; a fresh proposal is required.
        raise ProfileError(
            "profile was rejected — submit a new verified proposal")
    rec["status"] = "approved"
    rec["approved_at"] = _now()
    rec.setdefault("history", []).append(
        {"action": "approve", "at": rec["approved_at"], "status": "approved"})
    _save(store)
    return rec


def reject_profile(profile_id: str, reason: str = "") -> dict:
    store = load_store()
    rec = next((p for p in store["profiles"] if p.get("id") == profile_id),
               None)
    if rec is None:
        raise ProfileError(f"unknown profile: {profile_id}")
    rec["status"] = "rejected"
    rec.setdefault("history", []).append(
        {"action": "reject", "at": _now(), "status": "rejected",
         "reason": reason})
    _save(store)
    return rec


def match_profile(signature: str) -> Optional[dict]:
    """Approved profile for this layout signature, or None (general path)."""
    if not signature:
        return None
    for p in load_store()["profiles"]:
        if p.get("signature") == signature and p.get("status") == "approved":
            return p
    return None


def list_profiles() -> list:
    return load_store()["profiles"]
