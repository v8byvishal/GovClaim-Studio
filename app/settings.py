"""Phase 9.5 — application settings storage (letterhead & print).

Letterhead & Print settings control the A4 page margins used by every
PDF this application renders (CGHS draft PDFs, Railway draft PDFs, the
internal Railway consolidated bill, department annexures and multi-page
tables). The reserved letterhead area is the TOP margin: it stays
completely blank on every page (pre-printed hospital letterhead — the
application never draws a logo or banner into it).

Hard rules:

* Settings persist to a local JSON file (never uploaded, never sent to
  any external service).
* Margin validation is strict: out-of-range or non-numeric values are
  rejected, never silently clamped.
* Presets (Standard / Short / Plain paper) are convenience selectors —
  manual adjustment after a preset is always allowed, and saved values
  are reloaded exactly as stored.
* ``Reset Defaults`` restores the factory defaults, which reproduce the
  historical page layout of Phases 1–9 (top 14, bottom 18, left 14,
  right 14 mm) so existing documents keep their exact look until the
  operator opts into a letterhead preset.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

__all__ = [
    "DEFAULT_LETTERHEAD", "PRESETS", "validate_letterhead",
    "load_letterhead", "save_letterhead", "reset_letterhead",
    "settings_file", "load_settings",
]

# Factory defaults — identical to the Phase 1–9 hard-coded layout
# (fpdf set_margins(14, 14, 14) + auto page break at 18 mm).
DEFAULT_LETTERHEAD = {"top": 14, "bottom": 18, "left": 14, "right": 14}

# Preset selections required by Phase 9.5 Section C.
# "Short" and "Plain" retain the CURRENT other margin values — they are
# applied on top of whatever is stored (or the defaults when nothing is
# stored yet); Standard is a fixed complete margin set.
PRESETS = {
    "standard": {"top": 60, "bottom": 20, "left": 12, "right": 12},
    "short": {"top": 45},        # other margins retained at save time
    "plain": {"top": 15},        # other margins retained at save time
}

# Strict validation ranges (millimetres). The printable height must stay
# positive: top + bottom must leave at least 40 mm of content area.
RANGES = {
    "top": (10, 150),
    "bottom": (14, 60),
    "left": (5, 60),
    "right": (5, 60),
}


class LetterheadError(ValueError):
    """Invalid letterhead margin payload (never silently corrected)."""


def settings_file() -> Path:
    """Path of the settings JSON file.

    ``GOVCLAIM_SETTINGS_PATH`` overrides it for isolated tests. In a
    frozen (PyInstaller) build settings live in the per-user data
    directory (the bundle directory is read-only); in a source checkout
    they live next to the other local data under ``data/``.
    """
    env = os.environ.get("GOVCLAIM_SETTINGS_PATH")
    if env:
        return Path(env)
    from .paths import is_frozen, user_data_dir
    if is_frozen():
        return user_data_dir() / "settings.json"
    from .paths import resource_root
    return resource_root() / "data" / "settings.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_letterhead(margins) -> dict:
    """Validate a letterhead margin object. Raises LetterheadError with
    an explicit message for every rejection — values are never guessed."""
    if not isinstance(margins, dict):
        raise LetterheadError("letterhead settings must be an object")
    unknown = set(margins) - set(DEFAULT_LETTERHEAD)
    if unknown:
        raise LetterheadError(
            "unknown letterhead field(s): " + ", ".join(sorted(unknown)))
    out = {}
    for key, default in DEFAULT_LETTERHEAD.items():
        if key not in margins:
            raise LetterheadError(f"missing letterhead field: {key}")
        raw = margins[key]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise LetterheadError(f"{key} margin must be a number (mm)")
        value = float(raw)
        lo, hi = RANGES[key]
        if not (lo <= value <= hi):
            raise LetterheadError(
                f"{key} margin {value} mm out of range {lo}–{hi} mm")
        # keep integer millimetres when the value is whole
        out[key] = int(value) if value == int(value) else value
    if out["top"] + out["bottom"] > 257:
        raise LetterheadError(
            "top + bottom margins leave no printable area on A4 (297 mm)")
    return out


def load_settings() -> dict:
    """Full settings document ({} when never saved / unreadable)."""
    path = settings_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_letterhead() -> dict:
    """Current letterhead margins; defaults when nothing was ever saved."""
    stored = (load_settings() or {}).get("letterhead")
    if not isinstance(stored, dict):
        return dict(DEFAULT_LETTERHEAD)
    try:
        return validate_letterhead(stored)
    except LetterheadError:
        # A corrupt stored block must not brick PDF generation — fall
        # back to factory defaults (and say so via load_settings callers).
        return dict(DEFAULT_LETTERHEAD)


def save_letterhead(margins: dict) -> dict:
    """Validate and persist letterhead margins; returns the saved set."""
    clean = validate_letterhead(margins)
    data = load_settings()
    data["letterhead"] = clean
    data["letterhead_updated_at"] = _now()
    path = settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(tmp, path)
    return dict(clean)


def reset_letterhead() -> dict:
    """Restore factory defaults (the Phase 1–9 layout)."""
    return save_letterhead(dict(DEFAULT_LETTERHEAD))


def apply_preset(name: str, current: Optional[dict] = None) -> dict:
    """Compute the margin set a preset selects.

    ``standard`` is a fixed complete set; ``short``/``plain`` change the
    top margin only and retain the current (or default) other values.
    """
    if name not in PRESETS:
        raise LetterheadError(
            f"unknown preset {name!r} — expected one of "
            + ", ".join(sorted(PRESETS)))
    base = dict(current or load_letterhead())
    base.update(PRESETS[name])
    return validate_letterhead(base)
