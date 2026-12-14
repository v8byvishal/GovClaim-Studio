"""Platform-aware path resolution for GovClaim Studio (Phase 10).

Two kinds of paths:

* **Resources** (read-only): static HTML/JS/CSS, DejaVu fonts and the
  CGHS rate catalogue. In a PyInstaller build these live inside the
  bundle (``sys._MEIPASS``); in development they live in the repository
  — the development layout is byte-identical to Phases 1-9.

* **User data** (writable): encrypted claim files, the user-imported
  Railway catalogue, the PID file used by ``STOP_GOVCLAIM_STUDIO.bat``.
  In a build these live under the current Windows user's application-data
  directory (``%LOCALAPPDATA%\\GovClaimStudio``), so application updates
  never overwrite stored claims and no writable data ships inside the
  distributable package. The DPAPI-protected key path lives there too
  (see :func:`app.crypto.key_file_path`).

Nothing here weakens encryption or changes development behaviour.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "GovClaimStudio"

__all__ = ["APP_NAME", "is_frozen", "resource_root", "user_data_dir",
           "claims_dir", "railway_catalogue_file", "pid_file_path"]


def is_frozen() -> bool:
    """True inside a PyInstaller build (the Windows portable EXE)."""
    return bool(getattr(sys, "frozen", False))


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def resource_root() -> Path:
    """Root of read-only bundled resources (static, fonts, CGHS rates)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return _repo_root()


def user_data_dir() -> Path:
    """Writable per-user data directory (never inside the package).

    Windows: ``%LOCALAPPDATA%\\GovClaimStudio`` (falls back to
    ``~/AppData/Local/GovClaimStudio`` if the variable is unset).
    Non-Windows development keeps an XDG-style location; the repository
    ``data/`` layout is used for claims/catalogue only when NOT frozen,
    exactly as in Phases 1-9.
    """
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
        return root / APP_NAME
    xdg = os.environ.get("XDG_DATA_HOME")
    root = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return root / "govclaim-studio"


def claims_dir() -> Path:
    """Encrypted claims root: repository ``data/claims`` in development,
    ``%LOCALAPPDATA%\\GovClaimStudio\\claims`` inside a build."""
    if is_frozen():
        return user_data_dir() / "claims"
    return _repo_root() / "data" / "claims"


def railway_catalogue_file() -> Path:
    """User-imported Railway catalogue: repository path in development,
    ``%LOCALAPPDATA%\\GovClaimStudio\\catalogue\\`` inside a build."""
    if is_frozen():
        return user_data_dir() / "catalogue" / "railway_rates.json"
    return _repo_root() / "data" / "catalogue" / "railway_rates.json"


def pid_file_path() -> Path:
    """PID file written by the packaged EXE so STOP_GOVCLAIM_STUDIO.bat
    can terminate exactly this process (never unrelated processes)."""
    return user_data_dir() / "govclaim.pid"
