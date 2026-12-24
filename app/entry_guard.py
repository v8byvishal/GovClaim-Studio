"""Shared startup boundary verification for all supported entrypoints.

``app.server.main()`` is the single secured application bootstrap, reached by:

* ``python app.py`` (minimal secure launcher)
* ``python -m app.server``
* ``packaging/windows/entry.py`` (PyInstaller / START_GOVCLAIM_STUDIO.bat)

The original unauthenticated plaintext SQLite server is preserved byte-for-byte
inside ``reference/original_legacy_app.zip`` as the sole non-importable member
``original_legacy_app.py.txt`` (2,801 bytes, SHA-256
``550d20f3e533b2c67272ac95341974009b0a6e54b6143b4d035a814ecce527d4``). The
ZIP has no ``.py``, ``.pyc`` or ``__main__.py`` member and is historical
reference material only: it must never be extracted, renamed and launched as
the application.

``verify_entrypoint_boundary()`` fails fast if:

* the host is not loopback-only,
* the preserved legacy archive, its archived source member, or the secure root
  launcher changed, or a plain-text executable legacy copy reappears,
* a non-empty (or unreadable) plaintext ``claims.db`` exists in the repo root.

Legacy claim data is never deleted, overwritten, or imported: the check opens
``claims.db`` read-only solely to refuse startup while it exists.
"""
from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
import zipfile
from pathlib import Path

from .paths import is_frozen, resource_root

# In development this is the repository root. Inside a PyInstaller onedir
# build it is sys._MEIPASS (_internal), where the read-only resources,
# secure launcher copy and preserved legacy archive are bundled.
# Using Path(__file__).resolve().parent.parent here breaks frozen builds
# because __file__ points into the bundled PYZ (_internal/app/*.pyc).
ROOT = resource_root()
PRESERVED_APP_PY_SHA = (
    "550d20f3e533b2c67272ac95341974009b0a6e54b6143b4d035a814ecce527d4"
)
PRESERVED_APP_PY_SIZE = 2801
LEGACY_ARCHIVE = ROOT / "reference" / "original_legacy_app.zip"
LEGACY_ARCHIVE_SHA = (
    "0249b1e40bc4fc62f76ef27b77c66148d20e40906cd3c7ecc363301316b4dc40"
)
LEGACY_MEMBER = "original_legacy_app.py.txt"
SECURE_LAUNCHER_SHA = (
    "854bf8a4082e30d24aaad41022fb2739ba163b79ddb6f3a20005363628367b75"
)
LEGACY_DB = ROOT / "claims.db"


def verify_entrypoint_boundary(default_host: str = "127.0.0.1") -> None:
    """Fail fast if the shared entrypoint boundary is not intact."""
    if default_host != "127.0.0.1":
        raise RuntimeError("application must bind 127.0.0.1 only")
    if is_frozen():
        if importlib.util.find_spec("app.auth") is None:
            raise RuntimeError("owner authentication module is missing")
    elif not (ROOT / "app" / "auth.py").is_file():
        raise RuntimeError("owner authentication module is missing")
    ref_dir = ROOT / "reference"
    if ref_dir.is_dir() and any(ref_dir.glob("*.txt")):
        raise RuntimeError(
            "plain-text executable legacy reference detected — use the "
            "non-executable ZIP archive only")
    if (not LEGACY_ARCHIVE.is_file() or
            hashlib.sha256(LEGACY_ARCHIVE.read_bytes()).hexdigest()
            != LEGACY_ARCHIVE_SHA):
        raise RuntimeError(
            "preserved legacy archive checksum changed — review the "
            "authentication boundary before starting")
    try:
        with zipfile.ZipFile(LEGACY_ARCHIVE) as archive:
            names = archive.namelist()
            if names != [LEGACY_MEMBER] or any(
                    n.endswith((".py", ".pyc")) or n == "__main__.py"
                    for n in names):
                raise RuntimeError("preserved legacy archive member list changed")
            member = archive.read(LEGACY_MEMBER)
    except (zipfile.BadZipFile, KeyError) as exc:
        raise RuntimeError("preserved legacy archive is unreadable") from exc
    if (len(member) != PRESERVED_APP_PY_SIZE or
            hashlib.sha256(member).hexdigest() != PRESERVED_APP_PY_SHA):
        raise RuntimeError(
            "preserved legacy source checksum changed — review the "
            "authentication boundary before starting")
    app_py = ROOT / "app.py"
    if (not app_py.is_file() or
            hashlib.sha256(app_py.read_bytes()).hexdigest()
            != SECURE_LAUNCHER_SHA):
        raise RuntimeError(
            "root app.py secure launcher checksum changed — review the "
            "authentication boundary before starting")
    if LEGACY_DB.is_file():
        try:
            conn = sqlite3.connect(f"file:{LEGACY_DB}?mode=ro", uri=True)
            try:
                rows = conn.execute("SELECT count(*) FROM claims").fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error:
            rows = 1  # unreadable legacy DB — fail closed
        if rows:
            raise RuntimeError(
                "unauthenticated plaintext claims.db exists in the repository "
                "root — it is preserved untouched; move it out of the "
                "repository before starting the secure app")


__all__ = ["verify_entrypoint_boundary", "LEGACY_DB", "LEGACY_ARCHIVE",
           "LEGACY_MEMBER", "LEGACY_ARCHIVE_SHA", "PRESERVED_APP_PY_SHA",
           "PRESERVED_APP_PY_SIZE", "SECURE_LAUNCHER_SHA"]
