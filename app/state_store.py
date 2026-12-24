"""Encrypted local settings and claim revision history.

Incorporates the useful ``/api/settings`` and revision-numbering behaviour
of the user's supplied root ``app.py`` into the secure GovClaim Studio
backend — WITHOUT plaintext SQLite. Every record is sealed with the same
AES-256-GCM envelope and platform-protected key used for claims
(``app.crypto``), and lives under the scheme-isolated user data directory.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .crypto import ClaimCipherError, open_record, seal_record
from .paths import is_frozen, user_data_dir

__all__ = [
    "load_settings", "save_settings",
    "append_revision", "list_revisions",
]

DEFAULT_SETTINGS = {
    "top": 12, "right": 12, "bottom": 12, "left": 12,
    "paper": "A4", "orient": "portrait", "font": 11,
    "annex": 1, "hl": 0,
}


def _data_root() -> Path:
    return user_data_dir() if is_frozen() else \
        Path(__file__).resolve().parent.parent / "data"


def _settings_path() -> Path:
    return _data_root() / "settings.json"


def _revisions_path(scheme: str, claim_id: str) -> Path:
    return (_data_root() / "revisions" / scheme / f"{claim_id}.json")


def load_settings() -> dict:
    path = _settings_path()
    if not path.is_file():
        return dict(DEFAULT_SETTINGS)
    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
        raw = open_record("settings", "settings", envelope)
        data = json.loads(raw.decode("utf-8"))
        return {**DEFAULT_SETTINGS, **data} if isinstance(data, dict) \
            else dict(DEFAULT_SETTINGS)
    except (ClaimCipherError, OSError, ValueError, KeyError):
        return dict(DEFAULT_SETTINGS)


def save_settings(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("settings must be a JSON object")
    merged = {**DEFAULT_SETTINGS, **data}
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    envelope = seal_record(
        "settings", "settings",
        json.dumps(merged, ensure_ascii=False).encode("utf-8"))
    path.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
    return merged


def _read_revisions(scheme: str, claim_id: str) -> list:
    path = _revisions_path(scheme, claim_id)
    if not path.is_file():
        return []
    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
        raw = open_record("revisions", f"{scheme}:{claim_id}", envelope)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, list) else []
    except (ClaimCipherError, OSError, ValueError, KeyError):
        return []


def append_revision(scheme: str, claim_id: str,
                    snapshot: Optional[dict] = None,
                    reason: str = "", key: Optional[bytes] = None) -> int:
    """Append an encrypted revision entry and return the new 1-based rev."""
    entries = _read_revisions(scheme, claim_id)
    rev = len(entries) + 1
    entries.append({
        "rev": rev,
        "at": datetime.now(timezone.utc).isoformat(),
        "reason": str(reason or ""),
        "snapshot": snapshot,
    })
    path = _revisions_path(scheme, claim_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    envelope = seal_record(
        "revisions", f"{scheme}:{claim_id}",
        json.dumps(entries, ensure_ascii=False).encode("utf-8"), key=key)
    path.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
    return rev


def list_revisions(scheme: str, claim_id: str,
                   include_snapshots: bool = False) -> list:
    entries = _read_revisions(scheme, claim_id)
    if include_snapshots:
        return entries
    return [{"rev": e.get("rev"), "at": e.get("at"),
             "reason": e.get("reason")} for e in entries]
